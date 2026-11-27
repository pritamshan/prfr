"""Next-action recommendation (keyword fallback) and the issue-status write
path, tested against a fake asyncpg connection."""

import pytest

from mcp_server.tools.next_actions import advise_next_step, set_ticket_state


class _LeaseCtx:
    def __init__(self, row):
        self._canned_row = row
        self.executed = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def fetchrow(self, query, issue_id):
        return self._canned_row

    async def execute(self, query, *args):
        self.executed.append((query, args))
        return None


class _StubPool:
    def __init__(self, row):
        self._canned_row = row

    def acquire(self):
        return _LeaseCtx(self._canned_row)


@pytest.mark.asyncio
async def test_recommend_next_action_uses_quality_playbook():
    conn_pool = _StubPool(
        {
            "issue_id": "i1",
            "title": "Denim batch stitching defects",
            "description": "Stitching failures across delivered units.",
            "owner_team": "Quality Assurance",
            "assigned_to": "qa-lead@prfr.example",
            "status": "Open",
            "severity": "Critical",
            "priority": "P1",
            "customer_name": "Test Customer A",
        }
    )

    outcome = await advise_next_step(
        issue_id="i1",
        issue_summary="Customer reported stitching failures across multiple stores.",
        risk_level="Critical",
        db_pool=conn_pool,
    )

    assert "quarantine remaining inventory" in outcome["recommended_action"].lower()
    assert outcome["suggested_owner"] == "qa-lead@prfr.example"
    assert "product-quality problem" in outcome["rationale"].lower()


@pytest.mark.asyncio
async def test_recommend_next_action_uses_logistics_playbook():
    conn_pool = _StubPool(
        {
            "issue_id": "i2",
            "title": "Missing ASN for two pallet deliveries",
            "description": "Inbound labor scheduling is blocked without shipment notices.",
            "owner_team": "Logistics",
            "assigned_to": "logistics@prfr.example",
            "status": "Open",
            "severity": "High",
            "priority": "P2",
            "customer_name": "Test Customer B",
        }
    )

    outcome = await advise_next_step(
        issue_id="i2",
        issue_summary="Two pallet deliveries shipped without advance shipment notices.",
        risk_level="High",
        db_pool=conn_pool,
    )

    assert "restore missing paperwork or eta clarity" in outcome["recommended_action"].lower()
    assert outcome["suggested_owner"] == "logistics@prfr.example"
    assert "delivery and flow problem" in outcome["rationale"].lower()


@pytest.mark.asyncio
async def test_recommend_next_action_appends_missing_information():
    conn_pool = _StubPool(None)

    outcome = await advise_next_step(
        issue_id="i3",
        issue_summary="RFID scans are failing during store intake.",
        risk_level="Medium",
        missing_information=["affected SKU count", "whether tags failed in all stores"],
        db_pool=conn_pool,
    )

    assert "first confirm: affected sku count, whether tags failed in all stores." in outcome["recommended_action"].lower()
    assert outcome["urgency"] == "Medium"


@pytest.mark.asyncio
async def test_update_issue_status_rejects_non_open_closed_values():
    conn_pool = _StubPool(None)

    outcome = await set_ticket_state(
        issue_id="i4",
        new_status="Escalated",
        update_note="Routing through engineering.",
        db_pool=conn_pool,
    )

    assert outcome["error"] == "Issue status must be either 'Open' or 'Closed'."
    assert outcome["allowed_statuses"] == ["Closed", "Open"]
