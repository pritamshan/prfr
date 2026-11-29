"""The agent runtime for prfr.

Takes one user message, runs the model/tool conversation loop with a role
check in front of every tool call, records observability data along the way,
and returns a grounded `AssistantReply`.
"""

import json
import time
import uuid
from dataclasses import dataclass, field

from opentelemetry import trace
from opentelemetry.trace import StatusCode

from app.auth.keycloak import CallerIdentity
from app.auth.rbac import is_permitted
from app.agent.model_manager import EngineGateway, EngineReply
from app.agent.presentation import DisplayBundle, OperationOutcome, render_reply
from app.agent.prompts import compose_guidance
from app.agent.tool_registry import ToolCatalog
from app.observability.logging import (
    log_operation_call,
    log_access_refusal,
    save_fault,
    save_engine_call,
    save_operation_call,
    division_for_role,
)

_otel_tracer = trace.get_tracer("prfr.agent")

# Upper limit on how many tool_use rounds one turn may take. If the model keeps
# asking for tools beyond this, the turn ends with an error answer instead.
# TODO: move this (plus model name and max_tokens) into app/config.py Settings.
_OPERATION_ROUND_CAP = 10

# Which RBAC action each tool needs.
_OPERATION_PERMISSIONS: dict[str, str] = {
    "list_assigned_customers": "list_assigned_customers",
    "search_customers": "search_customer",
    "get_customer_profile": "read_customer_profile",
    "get_customer_issue_context": "read_customer_context",
    "get_open_issues": "read_issues",
    "get_all_open_issues": "read_all_issues",
    "get_issue_history": "read_issue_history",
    "recommend_next_action": "recommend_next_action",
    "update_issue_status": "update_issue",
    "create_next_action": "create_next_action",
    "update_customer_profile": "update_customer",
}


@dataclass
class AssistantReply:
    """What `PrfrAssistant.run()` hands back to the API layer.

    Attributes:
        request_id: ID of this turn, shared by its logs and spans.
        answer: Final answer text after presentation cleanup.
        risk_level: Critical/High/Medium/Low/Unknown, read from the answer text.
        tools_used: Tool names called this turn, de-duplicated, in call order.
        sources_used: Customer/issue IDs that grounded the answer, de-duplicated.
        latency_ms: Wall-clock duration of the turn.
        render_payload: Optional structured payload for the UI (see presentation.py).
        tool_results: `{tool_name, result}` envelopes captured this turn.
        rbac_denials: Tool calls the role check refused this turn.
    """

    request_id: str
    answer: str
    risk_level: str
    tools_used: list[str]
    sources_used: list[str]
    latency_ms: int
    render_payload: DisplayBundle | None = None
    tool_results: list[OperationOutcome] = field(default_factory=list)
    rbac_denials: list[dict] = field(default_factory=list)


class PrfrAssistant:
    """Runs the tool-use loop for exactly one user turn.

    Holds no per-conversation state; earlier turns arrive through `history`,
    which the caller loads from Redis.
    """

    def __init__(self, model_manager: EngineGateway, tool_registry: ToolCatalog):
        """Keep references to the shared model wrapper and tool registry.

        Args:
            model_manager: Wrapper used for every model call.
            tool_registry: Source of tool schemas and the tool dispatcher.
        """
        self._engine = model_manager
        self._catalog = tool_registry
