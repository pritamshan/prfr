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
