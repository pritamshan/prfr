"""PrfrAssistant's tool-use loop: tool routing, the one-time grounding retry,
history replay and response shaping, using a fake registry and fake model."""

from types import SimpleNamespace
from copy import deepcopy

import pytest

from app.agent.agent import PrfrAssistant
from app.auth.keycloak import CallerIdentity


class _LeaseCtx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, *args, **kwargs):
        return None


class _StubPool:
    def acquire(self):
        return _LeaseCtx()


class _StubCatalog:
    def __init__(self):
        self._pool_handle = _StubPool()

    def tool_specs(self):
        return [
            {"name": "list_assigned_customers"},
            {"name": "get_customer_profile"},
            {"name": "get_open_issues"},
        ]

    async def call_tool(self, name: str, arguments: dict, **extra_kwargs):
        if name == "list_assigned_customers":
            return {
                "customers": [
                    {
                        "customer_id": "00000000-0000-0000-0000-000000000001",
                        "name": "Test Customer A",
                        "tier": "Enterprise",
                        "region": "AMER",
                        "contract_status": "Active",
                    },
                    {
                        "customer_id": "00000000-0000-0000-0000-000000000002",
                        "name": "Test Customer B",
                        "tier": "Mid-market",
                        "region": "EMEA",
                        "contract_status": "Active",
                    },
                ]
            }
        if name == "get_customer_profile":
            return {
                "customer_id": "00000000-0000-0000-0000-000000000001",
                "name": "Test Customer A",
                "tier": "Enterprise",
            }
        if name == "get_open_issues":
            return {
                "issues": [
                    {
                        "issue_id": "11111111-0000-0000-0000-000000000001",
                        "title": "Login portal outage",
                        "status": "Open",
                        "severity": "Critical",
                        "priority": "P1",
                        "assigned_to": "eng-lead@prfr.example",
                    }
                ]
            }
        return {"error": f"unexpected tool {name}"}


class _StubEngineGateway:
    def __init__(self, responses):
        self._queued = list(responses)
        self.calls = []
        self.model = "claude-sonnet-4-6"

    async def generate(self, messages, tools=None, system=None, max_tokens=4096):
        self.calls.append({
            "messages": deepcopy(messages),
            "tools": deepcopy(tools),
            "system": system,
        })
        return self._queued.pop(0)


def _tiny_tally():
    return SimpleNamespace(
        input_tokens=1,
        output_tokens=1,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )


def _ticket_call_reply():
    return SimpleNamespace(
        model="claude-sonnet-4-6",
        stop_reason="tool_use",
        usage=_tiny_tally(),
        content=[
            SimpleNamespace(
                type="tool_use",
                name="get_open_issues",
                id="toolu_123",
                input={"customer_id": "00000000-0000-0000-0000-000000000001"},
            )
        ],
    )


def _client_call_reply():
    return SimpleNamespace(
        model="claude-sonnet-4-6",
        stop_reason="tool_use",
        usage=_tiny_tally(),
        content=[
            SimpleNamespace(
                type="tool_use",
                name="get_customer_profile",
                id="toolu_001",
                input={"customer_name": "Test Customer A"},
            )
        ],
    )


def _assigned_clients_call_reply():
    return SimpleNamespace(
        model="claude-sonnet-4-6",
        stop_reason="tool_use",
        usage=_tiny_tally(),
        content=[
            SimpleNamespace(
                type="tool_use",
                name="list_assigned_customers",
                id="toolu_777",
                input={},
            )
        ],
    )


def _final_answer_reply(wording: str):
    return SimpleNamespace(
        model="claude-sonnet-4-6",
        stop_reason="end_turn",
        usage=_tiny_tally(),
        content=[SimpleNamespace(type="text", text=wording)],
    )


@pytest.mark.asyncio
async def test_issue_list_finishes_without_auto_summary_enrichment(monkeypatch):
    async def _do_nothing(*call_args, **extra_kw):
        return {}

    monkeypatch.setattr("app.agent.agent.save_engine_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.save_operation_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.log_operation_call", lambda *call_args, **extra_kw: None)

    engine = _StubEngineGateway([
        _client_call_reply(),
        _ticket_call_reply(),
        _final_answer_reply("Here are the open issues."),
    ])
    assistant = PrfrAssistant(model_manager=engine, tool_registry=_StubCatalog())
    caller = CallerIdentity(id="u1", email="kate@prfr.example", role="sales_user")

    outcome = await assistant.run(
        user_query="What are the open issues for Test Customer A?",
        user=caller,
        session_context={},
        session_id="sess-1",
        history=[],
    )

    assert outcome.answer == "Here are the open issues."
    assert len(engine.calls) == 3


@pytest.mark.asyncio
async def test_agent_allows_model_to_choose_assigned_customer_tool(monkeypatch):
    async def _do_nothing(*call_args, **extra_kw):
        return {}

    monkeypatch.setattr("app.agent.agent.save_engine_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.save_operation_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.log_operation_call", lambda *call_args, **extra_kw: None)

    engine = _StubEngineGateway([
        _assigned_clients_call_reply(),
        _final_answer_reply("Here are your assigned customers."),
    ])
    assistant = PrfrAssistant(model_manager=engine, tool_registry=_StubCatalog())
    caller = CallerIdentity(id="u1", email="kate@prfr.example", role="sales_user")

    outcome = await assistant.run(
        user_query="What are the customer I handle?",
        user=caller,
        session_context={},
        session_id="sess-2",
        history=[],
    )

    assert outcome.answer == "Here are your assigned customers."
    assert outcome.tools_used == ["list_assigned_customers"]
    assert outcome.render_payload["mode"] == "name_list"
    assert [element["primary"] for element in outcome.render_payload["items"]] == [
        "Test Customer A",
        "Test Customer B",
    ]
    assert len(engine.calls) == 2


@pytest.mark.asyncio
async def test_agent_retries_once_for_ungrounded_live_data_answer(monkeypatch):
    async def _do_nothing(*call_args, **extra_kw):
        return {}

    monkeypatch.setattr("app.agent.agent.save_engine_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.save_operation_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.log_operation_call", lambda *call_args, **extra_kw: None)

    engine = _StubEngineGateway([
        _final_answer_reply("Direct answer"),
        _client_call_reply(),
        _ticket_call_reply(),
        _final_answer_reply("Grounded answer"),
    ])
    assistant = PrfrAssistant(model_manager=engine, tool_registry=_StubCatalog())
    caller = CallerIdentity(id="u1", email="kate@prfr.example", role="sales_user")

    outcome = await assistant.run(
        user_query="What are the open issues for Test Customer A?",
        user=caller,
        session_context={},
        session_id="sess-3",
        history=[],
    )

    assert outcome.answer == "Grounded answer"
    assert any(
        isinstance(invocation["messages"][-1]["content"], str)
        and "You have not used any tools yet" in invocation["messages"][-1]["content"]
        for invocation in engine.calls
    )


@pytest.mark.asyncio
async def test_agent_uses_grounded_history_not_raw_answer(monkeypatch):
    async def _do_nothing(*call_args, **extra_kw):
        return {}

    monkeypatch.setattr("app.agent.agent.save_engine_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.save_operation_call", _do_nothing)
    monkeypatch.setattr("app.agent.agent.log_operation_call", lambda *call_args, **extra_kw: None)

    engine = _StubEngineGateway([
        _client_call_reply(),
        _ticket_call_reply(),
        _final_answer_reply("Here are the open issues."),
    ])
    assistant = PrfrAssistant(model_manager=engine, tool_registry=_StubCatalog())
    caller = CallerIdentity(id="u1", email="kate@prfr.example", role="sales_user")

    await assistant.run(
        user_query="What are the open issues for Test Customer A?",
        user=caller,
        session_context={},
        session_id="sess-4",
        history=[
            {
                "user_query": "What customers do I handle?",
                "assistant_memory": "Grounded prior turn summary: tools used [list_assigned_customers], sources [c1, c2], risk level [Unknown].",
            }
        ],
    )

    assert engine.calls[0]["messages"][1]["content"].startswith("Grounded prior turn summary:")
