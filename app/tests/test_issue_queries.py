"""Issue query handlers, tested against a fake asyncpg connection."""

import pytest

from mcp_server.tools.issues import open_tickets_for_client


class _LeaseCtx:
    def __init__(self, conn):
        self._link = conn

    async def __aenter__(self):
        return self._link

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _StubPool:
    def __init__(self, conn):
        self._link = conn

    def acquire(self):
        return _LeaseCtx(self._link)


class _StubLink:
    def __init__(self):
        self.fetch_calls = []

    async def fetchrow(self, query, customer_id):
        return {"account_owner_email": "kate@prfr.example"}

    async def fetch(self, query, customer_id):
        self.fetch_calls.append((query, customer_id))
        return []


@pytest.mark.asyncio
async def test_get_open_issues_interpolates_order_by_sql():
    link = _StubLink()
    conn_pool = _StubPool(link)

    await open_tickets_for_client(
        customer_id="00000000-0000-0000-0000-000000000003",
        db_pool=conn_pool,
        user_role="support_user",
        user_email="jack@prfr.example",
    )

    assert link.fetch_calls
    ask_text, client_ref = link.fetch_calls[0]
    assert client_ref == "00000000-0000-0000-0000-000000000003"
    assert "ORDER BY" in ask_text
    assert "{_ISSUE_ORDER_BY}" not in ask_text
