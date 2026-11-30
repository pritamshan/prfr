"""Observability for prfr: tracing setup, JSON logs to stdout, durable
Postgres writes, and the queries behind the admin observability endpoints.
Routes and the agent call these helpers instead of writing SQL or log
records themselves."""

import json
import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import asyncpg
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.trace import StatusCode

from app.observability.pricing import price_call_usd

if TYPE_CHECKING:
    from app.agent.model_manager import EngineReply

app_log = logging.getLogger("prfr")
logging.basicConfig(level=logging.INFO, format="%(message)s")


def init_tracing(endpoint: str, service_name: str = "prfr-assistant") -> None:
    """Send spans to an OTLP/HTTP collector, if one is configured.

    Does nothing when no endpoint is given here or in the environment; the
    app then relies only on stdout logs and Postgres rows.

    Args:
        endpoint: OTLP endpoint; `OTEL_EXPORTER_OTLP_ENDPOINT` is used if empty.
        service_name: Name put on spans; `OTEL_SERVICE_NAME` wins if set.
    """
    import os
    endpoint = endpoint or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    service_name = os.environ.get("OTEL_SERVICE_NAME", service_name)
    if not endpoint:
        return
    otel_resource = Resource(attributes={"service.name": service_name})
    supplier = TracerProvider(resource=otel_resource)
    supplier.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(supplier)
    logging.getLogger("prfr").info(f'{{"event":"otel_init","service":"{service_name}","endpoint":"{endpoint}"}}')


def _utc_stamp() -> str:
    """Current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def division_for_role(role: str) -> str:
    """Turn a role into the department name shown in logs and dashboards.

    Args:
        role: `sales_user`, `support_user`, `admin`, or anything else.

    Returns:
        "Sales", "Support", "Admin", or "Unknown".
    """
    return {
        "sales_user": "Sales",
        "support_user": "Support",
        "admin": "Admin",
    }.get(role, "Unknown")


def log_http_call(
    request_id: str,
    session_id: str | None,
    user_id: str,
    user_role: str,
    query: str,
    started_at: float,
    success: bool,
) -> None:
    """Log a finished HTTP request as JSON and tag the current span.

    Args:
        request_id: ID of the request.
        session_id: Session ID, if any.
        user_id: Caller's ID.
        user_role: Caller's role.
        query: Chat message (first 200 characters are logged).
        started_at: `time.monotonic()` taken when the request began.
        success: Whether the request succeeded.
    """
    duration_ms = int((time.monotonic() - started_at) * 1000)
    stored = {
        "event": "request",
        "request_id": request_id,
        "session_id": session_id,
        "user_id": user_id,
        "user_role": user_role,
        "query": query[:200],
        "latency_ms": duration_ms,
        "success": success,
        "timestamp": _utc_stamp(),
    }
    app_log.info(json.dumps(stored))

    trace_span = trace.get_current_span()
    trace_span.set_attributes({
        "request.id": request_id,
        "session.id": session_id or "",
        "user.id": user_id,
        "user.role": user_role,
        "user.department": division_for_role(user_role),
        "request.latency_ms": duration_ms,
        "request.success": success,
    })


def log_operation_call(
    request_id: str,
    user_id: str,
    tool_name: str,
    input_json: dict,
    output_summary: str,
    latency_ms: int,
    success: bool,
    error: str | None = None,
) -> None:
    """Log a tool call as JSON; on failure, also mark the current span as errored.

    Args:
        request_id: ID of the request that made the call.
        user_id: Caller's ID.
        tool_name: Tool that ran.
        input_json: Tool arguments.
        output_summary: Text summary of the result (first 200 characters logged).
        latency_ms: Duration of the call.
        success: Whether it succeeded.
        error: Error text when it failed.
    """
    stored = {
        "event": "tool_call",
        "request_id": request_id,
        "user_id": user_id,
        "tool_name": tool_name,
        "input": input_json,
        "output_summary": output_summary[:200],
        "latency_ms": latency_ms,
        "success": success,
        "error": error,
        "timestamp": _utc_stamp(),
    }
    app_log.info(json.dumps(stored))

    if not success and error:
        trace_span = trace.get_current_span()
        trace_span.set_status(StatusCode.ERROR, error)
        trace_span.record_exception(Exception(error))


def log_access_refusal(
    request_id: str,
    user_role: str,
    requested_action: str,
) -> None:
    """Log an RBAC refusal as JSON and add a span event for it.

    Args:
        request_id: ID of the refused request.
        user_role: Role that was refused.
        requested_action: The action that was refused.
    """
    stored = {
        "event": "rbac_denial",
        "request_id": request_id,
        "user_role": user_role,
        "requested_action": requested_action,
        "allowed": False,
        "timestamp": _utc_stamp(),
    }
    app_log.info(json.dumps(stored))

    trace.get_current_span().add_event("rbac_denial", {
        "user_role": user_role,
        "requested_action": requested_action,
    })


async def save_operation_call(
    db_pool: asyncpg.Pool,
    session_id: str | None,
    request_id: str,
    user_id: str,
    tool_name: str,
    input_json: dict,
    output_summary: str,
    success: bool,
    latency_ms: int,
    error_message: str | None = None,
) -> None:
    """Save one tool call to `tool_call_logs`.

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session ID, if any.
        request_id: ID of the request that made the call.
        user_id: Caller's ID.
        tool_name: Tool that ran.
        input_json: Tool arguments, stored as JSON.
        output_summary: Result summary (cut to 500 characters).
        success: Whether it succeeded.
        latency_ms: Duration of the call.
        error_message: Error text when it failed.
    """
    async with db_pool.acquire() as link:
        await link.execute(
            """
            INSERT INTO tool_call_logs
              (session_id, request_id, user_id, tool_name, input_json, output_summary, success, latency_ms, error_message)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            session_id, request_id, user_id, tool_name,
            json.dumps(input_json), output_summary[:500],
            success, latency_ms, error_message,
        )


async def save_fault(
    db_pool: asyncpg.Pool,
    *,
    error_scope: str,
    error_message: str,
    session_id: str | None = None,
    request_id: str | None = None,
    user_id: str | None = None,
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    error_details: dict[str, Any] | None = None,
) -> None:
    """Save one error to `error_logs`.

    Every failure path (auth, api, tool, rbac, llm, agent) writes through
    here, so all errors share one table and one shape.

    Args:
        db_pool: Shared asyncpg pool.
        error_scope: Failure category, e.g. "auth", "api", "tool", "rbac", "llm", "agent".
        error_message: Readable message (cut to 1000 characters).
        session_id: Session ID, if any.
        request_id: Request ID, if any.
        user_id: Affected user's ID, if any.
        user_email: Affected user's email, if any.
        user_role: Affected user's role, if any.
        department: Department, if any.
        error_details: Extra structured context, stored as JSON.
    """
    async with db_pool.acquire() as link:
        await link.execute(
            """
            INSERT INTO error_logs
              (session_id, request_id, user_id, user_email, user_role, department,
               error_scope, error_message, error_details)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            session_id,
            request_id,
            user_id,
            user_email,
            user_role,
            department,
            error_scope,
            error_message[:1000],
            json.dumps(error_details or {}),
        )


async def save_turn_trace(
    db_pool: asyncpg.Pool,
    session_id: str | None,
    request_id: str,
    user_id: str,
    user_query: str,
    agent_response: str,
    tools_used: list[str],
    role_checked: str,
    grounding_sources: list[str],
    latency_ms: int,
) -> None:
    """Save one finished agent turn to `agent_traces`.

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session ID, if any.
        request_id: ID of the turn.
        user_id: Caller's ID.
        user_query: User message (cut to 500 characters).
        agent_response: Final answer (cut to 2000 characters).
        tools_used: Tool names, stored as JSON.
        role_checked: Caller's role at the time.
        grounding_sources: Cited source IDs, stored as JSON.
        latency_ms: Turn duration.
    """
    async with db_pool.acquire() as link:
        await link.execute(
            """
            INSERT INTO agent_traces
              (session_id, request_id, user_id, user_query, agent_response, tools_used,
               role_checked, grounding_sources, latency_ms)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            session_id, request_id, user_id, user_query[:500], agent_response[:2000],
            json.dumps(tools_used), role_checked,
            json.dumps(grounding_sources), latency_ms,
        )


async def upsert_visit(
    db_pool: asyncpg.Pool,
    session_id: str,
    user_id: str,
    user_email: str,
    user_role: str,
) -> None:
    """Create the session's `agent_sessions` row, or refresh it if it exists.

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session ID.
        user_id: Owner's ID.
        user_email: Owner's email.
        user_role: Owner's role.
    """
    async with db_pool.acquire() as link:
        await link.execute(
            """
            INSERT INTO agent_sessions
              (session_id, user_id, user_email, user_role, department, started_at, last_activity_at)
            VALUES ($1, $2, $3, $4, $5, now(), now())
            ON CONFLICT (session_id) DO UPDATE
              SET last_activity_at = now(),
                  user_email = EXCLUDED.user_email,
                  user_role = EXCLUDED.user_role,
                  department = EXCLUDED.department
            """,
            session_id,
            user_id,
            user_email,
            user_role,
            division_for_role(user_role),
        )
