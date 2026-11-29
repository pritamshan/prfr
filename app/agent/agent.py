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

    async def run(
        self,
        user_query: str,
        user: CallerIdentity,
        session_context: dict,
        session_id: str,
        history: list[dict] | None = None,
    ) -> AssistantReply:
        """Answer `user_query` by looping model calls and permitted tool calls.

        Args:
            user_query: The message the user sent this turn.
            user: Authenticated identity used for RBAC and logging.
            session_context: Placeholder for future session context; not read by the loop.
            session_id: Session ID attached to logs, spans and stored rows.
            history: Earlier compact turns (`user_query` / `assistant_memory`),
                oldest first. None or empty for a new session.

        Returns:
            The shaped `AssistantReply` for this turn.
        """
        req_ref = str(uuid.uuid4())
        begin = time.monotonic()
        division = division_for_role(user.role)

        # Earlier turns are replayed as the user's question plus the short
        # grounded summary that SessionCache saved, never the full old answer.
        dialogue: list[dict] = []
        for exchange in (history or []):
            dialogue.append({"role": "user", "content": exchange["user_query"]})
            helper_recall = exchange.get("assistant_memory")
            if helper_recall:
                dialogue.append({"role": "assistant", "content": helper_recall})
        dialogue.append({"role": "user", "content": user_query})

        guidance = compose_guidance(
            user.role,
            user.email,
        )
        operations = self._catalog.tool_specs()
        operations_used: list[str] = []
        access_denials: list[dict] = []
        origins_used: list[str] = []
        collected_operation_outcomes: list[OperationOutcome] = []
        verdict = ""
        prompted_anchoring_reattempt = False
        operation_cycles = 0

        # Keep calling the model until it finishes the turn (possibly after one
        # forced grounding retry), the round limit is hit, or it stops for an
        # unexpected reason.
        while True:
            with _otel_tracer.start_as_current_span("llm.completion") as engine_trace_span:
                engine_trace_span.set_attribute("llm.model", self._engine.model)
                engine_trace_span.set_attribute("llm.message_count", len(dialogue))
                engine_trace_span.set_attribute("session.id", session_id)
                engine_trace_span.set_attribute("request.id", req_ref)
                engine_trace_span.set_attribute("user.id", user.id)
                engine_trace_span.set_attribute("user.role", user.role)
                engine_trace_span.set_attribute("user.department", division)
                try:
                    reply: EngineReply = await self._engine.generate(
                        messages=dialogue,
                        tools=operations,
                        system=guidance,
                    )
                except Exception as err:
                    await save_fault(
                        db_pool=self._catalog._pool_handle,
                        session_id=session_id,
                        request_id=req_ref,
                        user_id=user.id,
                        user_email=user.email,
                        user_role=user.role,
                        department=division,
                        error_scope="llm",
                        error_message=str(err),
                        error_details={"stage": "tool_loop", "message_count": len(dialogue)},
                    )
                    engine_trace_span.set_status(StatusCode.ERROR, str(err))
                    raise
                await save_engine_call(
                    db_pool=self._catalog._pool_handle,
                    session_id=session_id,
                    request_id=req_ref,
                    user_id=user.id,
                    user_email=user.email,
                    user_role=user.role,
                    purpose="tool_loop",
                    response=reply,
                )
                engine_trace_span.set_attribute("llm.stop_reason", reply.stop_reason)

            if reply.stop_reason == "end_turn":
                # An answer with no tool use at all gets one nudge to fetch live
                # data first. The flag guarantees the nudge happens at most once.
                if not operations_used and not prompted_anchoring_reattempt:
                    prompted_anchoring_reattempt = True
                    dialogue.append(
                        {
                            "role": "user",
                            "content": (
                                "You have not used any tools yet. "
                                "If this answer depends on current customer, account, issue, assignment, history, "
                                "status, risk, or recommendation data, call the minimum relevant tool(s) now and "
                                "then answer. If the request does not depend on live business data, you may answer directly."
                            ),
                        }
                    )
                    continue
                verdict = next(
                    (chunk_item.text for chunk_item in reply.content if chunk_item.type == "text"), ""
                )
                break

            if reply.stop_reason == "tool_use":
                operation_cycles += 1
                if operation_cycles > _OPERATION_ROUND_CAP:
                    await save_fault(
                        db_pool=self._catalog._pool_handle,
                        session_id=session_id,
                        request_id=req_ref,
                        user_id=user.id,
                        user_email=user.email,
                        user_role=user.role,
                        department=division,
                        error_scope="agent",
                        error_message="Tool-use loop exceeded maximum rounds",
                        error_details={"max_tool_rounds": _OPERATION_ROUND_CAP, "tools_used": operations_used},
                    )
                    verdict = "I was unable to complete your request: the tool-use limit was reached."
                    break

                operation_chunks = [chunk_item for chunk_item in reply.content if chunk_item.type == "tool_use"]
                dialogue.append({"role": "assistant", "content": reply.content})

                # The model may ask for several tools in one response. Each call
                # is checked and run on its own, and every result goes back in a
                # single "user" message made of tool_result blocks.
                operation_outcomes: list[dict] = []
                for call_block in operation_chunks:
                    step = _OPERATION_PERMISSIONS.get(call_block.name, call_block.name)
                    if not is_permitted(user.role, step):
                        log_access_refusal(
                            request_id=req_ref,
                            user_role=user.role,
                            requested_action=step,
                        )
                        access_denials.append({
                            "request_id": req_ref,
                            "user_role": user.role,
                            "requested_action": step,
                            "allowed": False,
                        })
                        await save_fault(
                            db_pool=self._catalog._pool_handle,
                            session_id=session_id,
                            request_id=req_ref,
                            user_id=user.id,
                            user_email=user.email,
                            user_role=user.role,
                            department=division,
                            error_scope="rbac",
                            error_message=f"Access denied for action {step}",
                            error_details={"requested_action": step, "tool_name": call_block.name},
                        )
                        outcome = {"error": self._refusal_text(user.role, step, dict(call_block.input), dialogue)}
                    else:
                        additional = {
                            "user_role": user.role,
                            "user_email": user.email,
                        }
                        if call_block.name in ("create_next_action", "update_issue_status"):
                            additional["author"] = user.email
                            additional["author_role"] = user.role
                        with _otel_tracer.start_as_current_span(f"tool.{call_block.name}") as operation_trace_span:
                            operation_trace_span.set_attribute("tool.name", call_block.name)
                            operation_trace_span.set_attribute("user.role", user.role)
                            operation_trace_span.set_attribute("session.id", session_id)
                            operation_trace_span.set_attribute("request.id", req_ref)
                            operation_trace_span.set_attribute("user.id", user.id)
                            operation_trace_span.set_attribute("user.department", division)
                            began_at = time.monotonic()
                            outcome = await self._catalog.call_tool(call_block.name, dict(call_block.input), **additional)
                            operation_duration_ms = int((time.monotonic() - began_at) * 1000)
                            operation_trace_span.set_attribute("tool.latency_ms", operation_duration_ms)
                            operation_trace_span.set_attribute("tool.success", "error" not in outcome)
                            if "error" in outcome:
                                operation_trace_span.set_status(StatusCode.ERROR, outcome["error"])
                            log_operation_call(
                                request_id=req_ref,
                                user_id=user.id,
                                tool_name=call_block.name,
                                input_json=dict(call_block.input),
                                output_summary=str(outcome)[:200],
                                latency_ms=operation_duration_ms,
                                success="error" not in outcome,
                                error=outcome.get("error"),
                            )
                            await save_operation_call(
                                db_pool=self._catalog._pool_handle,
                                session_id=session_id,
                                request_id=req_ref,
                                user_id=user.id,
                                tool_name=call_block.name,
                                input_json=dict(call_block.input),
                                output_summary=str(outcome)[:200],
                                success="error" not in outcome,
                                latency_ms=operation_duration_ms,
                                error_message=outcome.get("error"),
                            )
                            if "error" in outcome:
                                await save_fault(
                                    db_pool=self._catalog._pool_handle,
                                    session_id=session_id,
                                    request_id=req_ref,
                                    user_id=user.id,
                                    user_email=user.email,
                                    user_role=user.role,
                                    department=division,
                                    error_scope="tool",
                                    error_message=outcome["error"],
                                    error_details={"tool_name": call_block.name, "tool_input": dict(call_block.input)},
                                )
                        operations_used.append(call_block.name)
                        collected_operation_outcomes.append({"tool_name": call_block.name, "result": outcome})
                        # Remember which customer/issue records backed this
                        # answer so they can be cited as sources.
                        if "customer_id" in outcome:
                            origins_used.append(outcome["customer_id"])
                        if "issue_id" in outcome:
                            origins_used.append(outcome["issue_id"])
                        if "issues" in outcome:
                            origins_used.extend(idx["issue_id"] for idx in outcome["issues"])

                    operation_outcomes.append({
                        "type": "tool_result",
                        "tool_use_id": call_block.id,
                        "content": json.dumps(outcome),
                    })

                dialogue.append({"role": "user", "content": operation_outcomes})

            else:
                verdict = "I was unable to complete your request."
                break

        duration_ms = int((time.monotonic() - begin) * 1000)
        unique_operations = list(dict.fromkeys(operations_used))
        unique_origins = list(dict.fromkeys(origins_used))
        verdict, display_bundle = render_reply(
            answer=verdict,
            tools_used=unique_operations,
            tool_results=collected_operation_outcomes,
            sources_used=unique_origins,
        )
        hazard_level = _detect_hazard_level(verdict)

        return AssistantReply(
            request_id=req_ref,
            answer=verdict,
            risk_level=hazard_level,
            tools_used=unique_operations,
            sources_used=unique_origins,
            latency_ms=duration_ms,
            render_payload=display_bundle,
            tool_results=collected_operation_outcomes,
            rbac_denials=access_denials,
        )

    def _refusal_text(
        self,
        caller_duty: str,
        step: str,
        operation_input: dict,
        dialogue: list[dict],
    ) -> str:
        """Explain an RBAC refusal and point the user to the right person.

        Looks through earlier tool results in this conversation for an issue
        assignee or account owner to name; falls back to generic wording.

        Args:
            caller_duty: Role of the user who was refused.
            step: The RBAC action that was refused.
            operation_input: Arguments of the refused call (may carry an issue_id).
            dialogue: The conversation so far.

        Returns:
            The refusal text returned to the model as the tool's error.
        """
        ticket_steward = self._find_ticket_assignee(dialogue, operation_input)
        portfolio_steward = self._find_portfolio_owner(dialogue)

        if caller_duty == "sales_user":
            if ticket_steward:
                return (
                    "Your role is read-only, so I cannot make that change. "
                    f"Please reach out to `{ticket_steward}` to update this issue."
                )
            return (
                "Your role is read-only, so I cannot make that change. "
                "Please reach out to the assigned owner for this issue."
            )

        if caller_duty == "support_user" and step in {"read_customer_profile", "update_customer"}:
            if portfolio_steward:
                return (
                    "I can help with issue data, but customer account data is handled by Sales. "
                    f"Please reach out to `{portfolio_steward}`."
                )
            return (
                "I can help with issue data, but customer account data is handled by Sales. "
                "Please reach out to the account owner."
            )

        return (
            f"Access denied: your role ({caller_duty}) cannot perform {step}. "
            "An admin is required for this action."
        )

    def _find_ticket_assignee(self, dialogue: list[dict], operation_input: dict) -> str | None:
        """Return the `assigned_to` of an issue seen in earlier tool results.

        Prefers the issue whose ID matches `tool_input["issue_id"]`; otherwise
        takes the first issue of the first `issues` list found.

        Args:
            dialogue: The conversation so far.
            operation_input: Arguments of the refused call.

        Returns:
            The assignee, or None if no issue list has been seen.
        """
        goal_ticket_ref = operation_input.get("issue_id")
        for note in dialogue:
            body_part = note.get("content")
            if not isinstance(body_part, list):
                continue
            for element in body_part:
                if not isinstance(element, dict) or element.get("type") != "tool_result":
                    continue
                try:
                    info = json.loads(element["content"])
                except (ValueError, TypeError):
                    continue
                tickets = info.get("issues")
                if not isinstance(tickets, list):
                    continue
                if goal_ticket_ref:
                    for ticket in tickets:
                        if ticket.get("issue_id") == goal_ticket_ref:
                            return ticket.get("assigned_to")
                if tickets:
                    return tickets[0].get("assigned_to")
        return None

    def _find_portfolio_owner(self, dialogue: list[dict]) -> str | None:
        """Return the first `account_owner` seen in earlier tool results.

        Args:
            dialogue: The conversation so far.

        Returns:
            The account owner, or None if none has been seen.
        """
        for note in dialogue:
            body_part = note.get("content")
            if not isinstance(body_part, list):
                continue
            for element in body_part:
                if not isinstance(element, dict) or element.get("type") != "tool_result":
                    continue
                try:
                    info = json.loads(element["content"])
                except (ValueError, TypeError):
                    continue
                if isinstance(info, dict) and info.get("account_owner"):
                    return info["account_owner"]
        return None


def _detect_hazard_level(wording: str) -> str:
    """Pick a risk level from the answer text by keyword.

    Checks "critical", "high", "medium", "low" in that order and returns the
    first one present (capitalised), or "Unknown" when none appear.

    Args:
        wording: Final answer text.

    Returns:
        The detected risk level.
    """
    lowered = wording.lower()
    for grade in ("critical", "high", "medium", "low"):
        if grade in lowered:
            return grade.capitalize()
    return "Unknown"
