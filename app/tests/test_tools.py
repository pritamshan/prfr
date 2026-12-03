"""Integration tests for the tool handlers and registry against a live
database seeded with db/seed.sql. The connection comes from
`app.config.settings`.

Seed records these tests rely on:
  Lanternfield Outfitters        owned by kate, 3 open issues; found by 'lantern'
  Fern & Fable Mercantile  found by the reordered query 'Fable & Fern'
  Copperline Emporium               owned by emma; found by 'copper'

KNOWN ISSUES CARRIED OVER FROM THE ORIGINAL TESTS (documented, not fixed):
  1. ToolCatalog(db_pool=...) is called without the required
     `model_manager` argument, so every test here errors with a TypeError
     before reaching the database.
  2. test_get_tool_definitions_returns_expected_tools expects 10 tools, but
     mcp_server/schemas.py defines 11.
  3. test_sales_user_cannot_read_unassigned_or_other_owned_customer expects
     "do not have access", but client_dossier filters by owner in SQL
     first, so a sales user gets "No client named ... found" instead.
"""

import pytest
import asyncpg
from app.config import config_values
from app.agent.tool_registry import ToolCatalog


@pytest.fixture
async def db_pool():
    conn_pool = await asyncpg.create_pool(config_values.database_url)
    yield conn_pool
    await conn_pool.close()


@pytest.mark.asyncio
async def test_get_tool_definitions_returns_expected_tools(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    operations = catalog.tool_specs()
    assert len(operations) == 10
    idents = {spec["name"] for spec in operations}
    assert "list_assigned_customers" in idents
    assert "get_customer_profile" in idents
    assert "create_next_action" in idents
    assert "get_customer_issue_context" in idents
    assert "update_customer_profile" in idents


@pytest.mark.asyncio
async def test_get_customer_profile_returns_lanternfield(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool("get_customer_profile", {"customer_name": "Lanternfield Outfitters"})
    assert outcome["name"] == "Lanternfield Outfitters"
    assert outcome["tier"] == "Enterprise"
    assert "customer_id" in outcome
    assert "support_owner" not in outcome


@pytest.mark.asyncio
async def test_search_customers_returns_name_only_matches(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool("search_customers", {"query": "lantern"})
    assert outcome["matches"]
    hit = outcome["matches"][0]
    assert set(hit) == {"customer_id", "name"}


@pytest.mark.asyncio
async def test_search_customers_matches_reordered_tokens(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool("search_customers", {"query": "Fable & Fern"})
    assert outcome["matches"]
    idents = {hit["name"] for hit in outcome["matches"]}
    assert "Fern & Fable Mercantile" in idents


@pytest.mark.asyncio
async def test_get_customer_issue_context_returns_minimal_fields(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool("get_customer_issue_context", {"customer_name": "Lanternfield Outfitters"})
    assert outcome["name"] == "Lanternfield Outfitters"
    assert set(outcome) == {"customer_id", "name", "account_owner"}


@pytest.mark.asyncio
async def test_get_customer_profile_unknown_returns_error(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool("get_customer_profile", {"customer_name": "No Such Client"})
    assert "error" in outcome


@pytest.mark.asyncio
async def test_get_open_issues_returns_lanternfield_issues(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    dossier = await catalog.call_tool("get_customer_profile", {"customer_name": "Lanternfield Outfitters"})
    tickets = await catalog.call_tool("get_open_issues", {"customer_id": dossier["customer_id"]})
    assert len(tickets["issues"]) == 3
    gravities = {idx["severity"] for idx in tickets["issues"]}
    assert "Critical" in gravities
    lead_ticket = tickets["issues"][0]
    assert lead_ticket["customer_name"] == "Lanternfield Outfitters"
    assert "account_owner" in lead_ticket


@pytest.mark.asyncio
async def test_get_issue_history_returns_updates(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    ticket_ref = "e0000000-0000-4000-8000-000000000001"
    timeline = await catalog.call_tool("get_issue_history", {"issue_id": ticket_ref})
    assert timeline["issue_id"] == ticket_ref
    assert len(timeline["updates"]) >= 3


@pytest.mark.asyncio
async def test_update_customer_profile_requires_fields(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "update_customer_profile",
        {"customer_id": "c0000000-0000-4000-8000-000000000001"},
    )
    assert outcome["error"] == "No customer fields were provided to update."


@pytest.mark.asyncio
async def test_sales_user_only_sees_assigned_customers(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "search_customers",
        {"query": "lantern"},
        user_role="sales_user",
        user_email="kate@prfr.example",
    )
    assert outcome["matches"]
    concealed = await catalog.call_tool(
        "search_customers",
        {"query": "copper"},
        user_role="sales_user",
        user_email="kate@prfr.example",
    )
    assert concealed["matches"] == []


@pytest.mark.asyncio
async def test_list_assigned_customers_returns_sales_users_accounts_only(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "list_assigned_customers",
        {},
        user_role="sales_user",
        user_email="kate@prfr.example",
    )
    assert outcome["count"] > 0
    idents = {client["name"] for client in outcome["customers"]}
    assert "Lanternfield Outfitters" in idents
    assert "Copperline Emporium" not in idents


@pytest.mark.asyncio
async def test_list_assigned_customers_blocks_support_users(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "list_assigned_customers",
        {},
        user_role="support_user",
        user_email="jack@prfr.example",
    )
    assert "cannot access customer account lists" in outcome["error"].lower()


@pytest.mark.asyncio
async def test_sales_user_cannot_read_unassigned_or_other_owned_customer(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "get_customer_profile",
        {"customer_name": "Copperline Emporium"},
        user_role="sales_user",
        user_email="kate@prfr.example",
    )
    assert "do not have access" in outcome["error"].lower()


@pytest.mark.asyncio
async def test_sales_user_cannot_read_other_owned_customer_issues(db_pool):
    catalog = ToolCatalog(db_pool=db_pool)
    outcome = await catalog.call_tool(
        "get_open_issues",
        {"customer_id": "c0000000-0000-4000-8000-000000000004"},
        user_role="sales_user",
        user_email="kate@prfr.example",
    )
    assert "do not have access" in outcome["error"].lower()
