"""SessionCache session behaviour, tested with an in-memory fake Redis."""

import pytest

from app.memory.redis_store import SessionCache


class _StubCache:
    def __init__(self):
        self.kv = {}
        self.hashes = {}
        self.lists = {}
        self.expiries = {}

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def hset(self, key, mapping):
        self.hashes[key] = {**self.hashes.get(key, {}), **mapping}

    async def expire(self, key, ttl):
        self.expiries[key] = ttl

    async def lrange(self, key, start, end):
        elements = list(self.lists.get(key, []))
        size = len(elements)
        if size == 0:
            return []
        if start < 0:
            start = max(size + start, 0)
        if end < 0:
            end = size + end
        end = min(end, size - 1)
        if start > end:
            return []
        return elements[start : end + 1]

    async def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)

    async def ltrim(self, key, start, end):
        elements = list(self.lists.get(key, []))
        size = len(elements)
        if start < 0:
            start = max(size + start, 0)
        if end < 0:
            end = size + end
        end = min(end, size - 1)
        self.lists[key] = elements[start : end + 1] if start <= end else []

    async def get(self, key):
        return self.kv.get(key)

    async def setex(self, key, ttl, value):
        self.kv[key] = value
        self.expiries[key] = ttl


@pytest.mark.asyncio
async def test_session_activity_and_history_preserve_order_and_ttl():
    keeper = SessionCache(_StubCache())
    await keeper.refresh_visit(
        "sess-1",
        user_id="u1",
        user_email="kate@prfr.example",
        user_role="sales_user",
    )
    await keeper.record_exchange(
        "sess-1",
        user_id="u1",
        user_email="kate@prfr.example",
        user_role="sales_user",
        user_query="First question",
        agent_response="First answer",
        risk_level="Low",
        tools_used=["get_open_issues"],
        sources_used=["c1"],
        latency_ms=123,
        render_payload={"mode": "issue_list", "items": [{"primary": "Login outage"}]},
    )
    await keeper.record_exchange(
        "sess-1",
        user_id="u1",
        user_email="kate@prfr.example",
        user_role="sales_user",
        user_query="Second question",
        agent_response="Second answer",
        risk_level="High",
        tools_used=["get_issue_history"],
        sources_used=["i1"],
        latency_ms=456,
        render_payload={"mode": "issue_history", "items": [{"content": "Updated"}]},
    )

    timeline = await keeper.read_memory("sess-1", user_id="u1")
    feed = await keeper.read_feed("sess-1", user_id="u1")

    assert [exchange["user_query"] for exchange in timeline] == ["First question", "Second question"]
    assert timeline[0]["grounded"] is True
    assert "Grounded prior turn summary" in timeline[0]["assistant_memory"]
    assert "First answer" not in timeline[0]["assistant_memory"]
    assert [element["question"] for element in feed] == ["First question", "Second question"]
    assert feed[0]["render_payload"]["mode"] == "issue_list"
    assert keeper._cache_backend.expiries["session:sess-1:meta"] > 0
    assert keeper._cache_backend.expiries["session:sess-1:activity"] > 0
    assert keeper._cache_backend.expiries["session:sess-1:history"] > 0


@pytest.mark.asyncio
async def test_ungrounded_turns_are_marked_as_unsafe_memory():
    keeper = SessionCache(_StubCache())
    await keeper.refresh_visit(
        "sess-2",
        user_id="u1",
        user_email="kate@prfr.example",
        user_role="sales_user",
    )
    await keeper.record_exchange(
        "sess-2",
        user_id="u1",
        user_email="kate@prfr.example",
        user_role="sales_user",
        user_query="Hello there",
        agent_response="General answer",
        risk_level="Unknown",
        tools_used=[],
        sources_used=[],
        latency_ms=10,
        render_payload=None,
    )

    timeline = await keeper.read_memory("sess-2", user_id="u1")
    assert timeline[0]["grounded"] is False
    assert "Do not rely on it" in timeline[0]["assistant_memory"]
