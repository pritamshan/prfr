"""Short-lived per-session state kept in Redis: session metadata, the UI
activity feed, and a compact grounded history. This is not an audit store;
the durable records live in Postgres (see app/observability/)."""

import json
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis

# TODO: make these Settings fields so TTL and list sizes can be tuned per
# deployment without editing code.
VISIT_TTL_SECONDS = 24 * 60 * 60
MEMORY_MAX_TURNS = 20
FEED_MAX_ITEMS = 100


class SessionCache:
    """Reads and writes the three Redis keys of a chat session: meta,
    activity feed and compact history."""

    def __init__(self, redis: aioredis.Redis):
        """Keep the shared Redis client.

        Args:
            redis: A `redis.asyncio.Redis` client.
        """
        self._cache_backend = redis

    def _header_key(self, visit_ref: str) -> str:
        """Key of the session's metadata hash."""
        return f"session:{visit_ref}:meta"

    def _feed_key(self, visit_ref: str) -> str:
        """Key of the session's UI activity list."""
        return f"session:{visit_ref}:activity"

    def _memory_key(self, visit_ref: str) -> str:
        """Key of the session's compact history list."""
        return f"session:{visit_ref}:history"

    async def refresh_visit(
        self,
        session_id: str,
        *,
        user_id: str,
        user_email: str,
        user_role: str,
    ) -> dict[str, str]:
        """Write/refresh the session metadata and restart the TTL on all three keys.

        `started_at` is kept from the existing metadata when present.

        Args:
            session_id: Session ID.
            user_id: Owner's user ID.
            user_email: Owner's email.
            user_role: Owner's role.

        Returns:
            The metadata that was written.
        """
        header_key = self._header_key(session_id)
        feed_key = self._feed_key(session_id)
        timeline_key = self._memory_key(session_id)
        moment = self._iso_now()
        prior = await self._cache_backend.hgetall(header_key)
        begun_at = prior.get("started_at", moment)
        header = {
            "session_id": session_id,
            "user_id": user_id,
            "user_email": user_email,
            "user_role": user_role,
            "started_at": begun_at,
            "last_activity_at": moment,
        }
        await self._cache_backend.hset(header_key, mapping=header)
        await self._cache_backend.expire(header_key, VISIT_TTL_SECONDS)
        await self._cache_backend.expire(feed_key, VISIT_TTL_SECONDS)
        await self._cache_backend.expire(timeline_key, VISIT_TTL_SECONDS)
        return header

    async def read_header(
        self,
        session_id: str,
        *,
        user_id: str,
    ) -> dict[str, str] | None:
        """Return the session metadata, but only to the user who owns it.

        Args:
            session_id: Session ID.
            user_id: Expected owner; a different owner counts as not found.

        Returns:
            The metadata dict, or None.
        """
        header = await self._cache_backend.hgetall(self._header_key(session_id))
        if not header or header.get("user_id") != user_id:
            return None
        return header

    async def read_memory(
        self,
        session_id: str,
        *,
        user_id: str,
        limit: int = MEMORY_MAX_TURNS,
    ) -> list[dict[str, Any]]:
        """Return the newest compact history turns (oldest of them first).

        Args:
            session_id: Session ID.
            user_id: Expected owner; otherwise an empty list is returned.
            limit: How many turns at most.

        Returns:
            Dicts with `user_query`, `assistant_memory` and `grounded`.
        """
        if not await self.read_header(session_id, user_id=user_id):
            return []
        unparsed_items = await self._cache_backend.lrange(
            self._memory_key(session_id),
            max(-limit, -MEMORY_MAX_TURNS),
            -1,
        )
        return [json.loads(element) for element in unparsed_items]

    async def record_exchange(
        self,
        session_id: str,
        *,
        user_id: str,
        user_email: str,
        user_role: str,
        user_query: str,
        agent_response: str,
        risk_level: str,
        tools_used: list[str],
        sources_used: list[str],
        latency_ms: int,
        render_payload: dict[str, Any] | None = None,
    ) -> None:
        """Record one finished turn in both the activity feed and the history.

        Refreshes the metadata/TTLs, appends a full entry to the activity
        list (for the UI) and a compact entry to the history list (for the
        model's next turn), trims both lists, and resets their TTLs.

        Args:
            session_id: Session ID.
            user_id: Owner's user ID.
            user_email: Owner's email.
            user_role: Owner's role.
            user_query: The user's message.
            agent_response: The final answer.
            risk_level: Risk level of this turn.
            tools_used: Tools called this turn.
            sources_used: Source IDs cited this turn.
            latency_ms: Turn duration.
            render_payload: Structured UI payload, if any.
        """
        await self.refresh_visit(
            session_id,
            user_id=user_id,
            user_email=user_email,
            user_role=user_role,
        )
        feed_record = json.dumps(
            {
                "question": user_query,
                "answer": agent_response,
                "risk_level": risk_level,
                "tools_used": tools_used,
                "sources_used": sources_used,
                "latency_ms": latency_ms,
                "render_payload": render_payload,
                "timestamp": self._iso_now(),
            }
        )
        timeline_record = json.dumps(
            {
                "user_query": user_query,
                "assistant_memory": _compose_memory_digest(
                    operations_used=tools_used,
                    origins_used=sources_used,
                    hazard_level=risk_level,
                ),
                "grounded": bool(tools_used),
            }
        )
        feed_key = self._feed_key(session_id)
        timeline_key = self._memory_key(session_id)
        await self._cache_backend.rpush(feed_key, feed_record)
        await self._cache_backend.ltrim(feed_key, -FEED_MAX_ITEMS, -1)
        await self._cache_backend.rpush(timeline_key, timeline_record)
        await self._cache_backend.ltrim(timeline_key, -MEMORY_MAX_TURNS, -1)
        await self._cache_backend.expire(feed_key, VISIT_TTL_SECONDS)
        await self._cache_backend.expire(timeline_key, VISIT_TTL_SECONDS)

    async def read_feed(
        self,
        session_id: str,
        *,
        user_id: str,
        limit: int = FEED_MAX_ITEMS,
    ) -> list[dict[str, Any]]:
        """Return the newest UI activity entries (oldest of them first).

        Args:
            session_id: Session ID.
            user_id: Expected owner; otherwise an empty list is returned.
            limit: How many entries at most.

        Returns:
            Activity entries (question, answer, risk level, tools, sources,
            latency, render payload, timestamp).
        """
        if not await self.read_header(session_id, user_id=user_id):
            return []
        unparsed_items = await self._cache_backend.lrange(
            self._feed_key(session_id),
            max(-limit, -FEED_MAX_ITEMS),
            -1,
        )
        return [json.loads(element) for element in unparsed_items]

    async def purge_visit(self, session_id: str) -> None:
        """Remove all three keys of a session right away (used when a session
        is ended, instead of waiting for the TTL).

        Args:
            session_id: Session ID.
        """
        await self._cache_backend.delete(
            self._header_key(session_id),
            self._feed_key(session_id),
            self._memory_key(session_id),
        )

    @staticmethod
    def _iso_now() -> str:
        """Current UTC time as an ISO 8601 string."""
        return datetime.now(UTC).isoformat()


def _compose_memory_digest(
    *,
    operations_used: list[str],
    origins_used: list[str],
    hazard_level: str,
) -> str:
    """Write the short "assistant_memory" text saved for later turns.

    The full answer is deliberately not stored. A turn without tools is
    marked as ungrounded; otherwise only the tool names, up to five source
    IDs and the risk level are kept, as soft context.

    Args:
        operations_used: Tools called this turn.
        origins_used: Source IDs cited this turn.
        hazard_level: Risk level of this turn.

    Returns:
        The summary sentence for the model's next turn.
    """
    if not operations_used:
        return "Previous turn ended without grounded retrieval. Do not rely on it."

    origin_digest = ", ".join(dict.fromkeys(origins_used[:5])) if origins_used else "none"
    operation_digest = ", ".join(dict.fromkeys(operations_used))
    return (
        "Grounded prior turn summary: "
        f"tools used [{operation_digest}], "
        f"sources [{origin_digest}], "
        f"risk level [{hazard_level or 'Unknown'}]. "
        "Use this only as soft context and always re-check current-turn facts with tools."
    )
