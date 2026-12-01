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


async def mark_visit_ended(
    db_pool: asyncpg.Pool,
    session_id: str,
    user_id: str,
) -> None:
    """Stamp `ended_at` on the user's session (kept if already set).

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session ID.
        user_id: Owner's ID; only that user's row is updated.
    """
    async with db_pool.acquire() as link:
        await link.execute(
            """
            UPDATE agent_sessions
            SET ended_at = COALESCE(ended_at, now()),
                last_activity_at = now()
            WHERE session_id = $1 AND user_id = $2
            """,
            session_id,
            user_id,
        )


async def save_engine_call(
    db_pool: asyncpg.Pool,
    session_id: str,
    request_id: str,
    user_id: str,
    user_email: str,
    user_role: str,
    purpose: str,
    response: "ModelResponse",
) -> dict:
    """Work out token usage and cost of one model call and save it to `llm_call_logs`.

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session ID.
        request_id: ID of the request the call belongs to.
        user_id: Caller's ID.
        user_email: Caller's email.
        user_role: Caller's role.
        purpose: What the call was for, e.g. "tool_loop".
        response: Model response from `EngineGateway` (its `usage` and `model` are read).

    Returns:
        Model name, token counts and `cost_usd`.
    """
    consumption = response.usage
    tokens_in = getattr(consumption, "input_tokens", 0) or 0
    tokens_out = getattr(consumption, "output_tokens", 0) or 0
    cache_write_tokens = getattr(consumption, "cache_creation_input_tokens", 0) or 0
    cache_hit_tokens = getattr(consumption, "cache_read_input_tokens", 0) or 0
    engine_name = str(response.model)
    tokens_total = tokens_in + tokens_out + cache_write_tokens + cache_hit_tokens
    price_usd = price_call_usd(
        engine_name,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        cache_creation_input_tokens=cache_write_tokens,
        cache_read_input_tokens=cache_hit_tokens,
    )

    async with db_pool.acquire() as link:
        await link.execute(
            """
            INSERT INTO llm_call_logs
              (session_id, request_id, user_id, user_email, user_role, model_name, purpose,
               input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens,
               total_tokens, cost_usd)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
            """,
            session_id,
            request_id,
            user_id,
            user_email,
            user_role,
            engine_name,
            purpose,
            tokens_in,
            tokens_out,
            cache_write_tokens,
            cache_hit_tokens,
            tokens_total,
            price_usd,
        )

    return {
        "model_name": engine_name,
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cache_creation_input_tokens": cache_write_tokens,
        "cache_read_input_tokens": cache_hit_tokens,
        "total_tokens": tokens_total,
        "cost_usd": price_usd,
    }


async def load_usage_overview(db_pool: asyncpg.Pool) -> dict:
    """Totals plus per-session token/cost usage for the admin usage page.

    Args:
        db_pool: Shared asyncpg pool.

    Returns:
        `summary` (totals over all sessions) and `sessions` (per-session
        usage and duration), newest session first.
    """
    async with db_pool.acquire() as link:
        stats_row = await link.fetchrow(
            """
            SELECT
              COUNT(*)::int AS total_sessions,
              COALESCE(SUM(usage.total_tokens), 0)::bigint AS total_tokens,
              COALESCE(SUM(usage.cost_usd), 0)::numeric AS total_cost_usd
            FROM agent_sessions sessions
            LEFT JOIN (
              SELECT session_id,
                     SUM(total_tokens) AS total_tokens,
                     SUM(cost_usd) AS cost_usd
              FROM llm_call_logs
              GROUP BY session_id
            ) usage ON usage.session_id = sessions.session_id
            """
        )
        db_rows = await link.fetch(
            """
            SELECT
              sessions.session_id,
              sessions.user_email,
              sessions.user_role,
              sessions.department,
              sessions.started_at,
              sessions.ended_at,
              sessions.last_activity_at,
              COALESCE(usage.total_tokens, 0)::bigint AS total_tokens,
              COALESCE(usage.total_cost_usd, 0)::numeric AS total_cost_usd,
              COALESCE(usage.model_calls, 0)::int AS model_calls,
              EXTRACT(
                EPOCH FROM (COALESCE(sessions.ended_at, sessions.last_activity_at) - sessions.started_at)
              )::bigint AS duration_seconds
            FROM agent_sessions sessions
            LEFT JOIN (
              SELECT
                session_id,
                SUM(total_tokens) AS total_tokens,
                SUM(cost_usd) AS total_cost_usd,
                COUNT(*) AS model_calls
              FROM llm_call_logs
              GROUP BY session_id
            ) usage ON usage.session_id = sessions.session_id
            ORDER BY sessions.started_at DESC
            """
        )

    return {
        "summary": {
            "total_sessions": stats_row["total_sessions"] or 0,
            "total_tokens": int(stats_row["total_tokens"] or 0),
            "total_cost_usd": float(stats_row["total_cost_usd"] or 0),
        },
        "sessions": [
            {
                "session_id": db_row["session_id"],
                "user_email": db_row["user_email"],
                "user_role": db_row["user_role"],
                "department": db_row["department"],
                "started_at": db_row["started_at"].isoformat() if db_row["started_at"] else None,
                "ended_at": db_row["ended_at"].isoformat() if db_row["ended_at"] else None,
                "last_activity_at": db_row["last_activity_at"].isoformat() if db_row["last_activity_at"] else None,
                "duration_seconds": int(db_row["duration_seconds"] or 0),
                "total_tokens": int(db_row["total_tokens"] or 0),
                "total_cost_usd": float(db_row["total_cost_usd"] or 0),
                "model_calls": int(db_row["model_calls"] or 0),
            }
            for db_row in db_rows
        ],
    }


def _compose_shared_filters(
    *,
    column_map: dict[str, str],
    caller_email: str | None,
    caller_duty: str | None,
    division: str | None,
    visit_ref: str | None,
    wording: str | None,
    begin: str | None,
    finish: str | None,
    ok_flag: bool | None = None,
) -> tuple[list[str], list[Any]]:
    """Build the WHERE pieces shared by the three observability list queries.

    Each caller passes `alias_map`, naming its own table-qualified column for
    each logical filter and an `{idx}` template for the free-text ILIKE
    expression. Values always go in as numbered `$N` parameters, never into
    the SQL text, so the query stays injection-safe.

    Args:
        column_map: Logical filter name (`user_email`, `user_role`,
            `department`, `session_id`, `created_at`, `text`, `success`)
            → SQL column/expression. Optional filters are skipped when their
            key is absent.
        caller_email: Exact-match filter.
        caller_duty: Exact-match filter.
        division: Exact-match filter.
        visit_ref: Exact-match filter.
        wording: Substring filter, via `alias_map["text"]`.
        begin: Inclusive ISO lower bound on created_at.
        finish: Inclusive ISO upper bound on created_at.
        ok_flag: Exact-match filter, only if `alias_map` has "success".

    Returns:
        (clause strings to join with AND, positional parameter values).
    """
    conditions: list[str] = []
    binds: list[Any] = []

    # Every equality filter goes through here, so $N numbering always
    # matches the position in `params`.
    def append_clause(col_expr: str, datum: Any, comparator: str = "=") -> None:
        binds.append(datum)
        conditions.append(f"{col_expr} {comparator} ${len(binds)}")

    if caller_email:
        append_clause(column_map["user_email"], caller_email)
    if caller_duty:
        append_clause(column_map["user_role"], caller_duty)
    if division:
        append_clause(column_map["department"], division)
    if visit_ref:
        append_clause(column_map["session_id"], visit_ref)
    if ok_flag is not None and "success" in column_map:
        append_clause(column_map["success"], ok_flag)
    if begin and "created_at" in column_map:
        binds.append(begin)
        conditions.append(f"{column_map['created_at']} >= ${len(binds)}::timestamp")
    if finish and "created_at" in column_map:
        binds.append(finish)
        conditions.append(f"{column_map['created_at']} <= ${len(binds)}::timestamp")
    if wording and "text" in column_map:
        binds.append(f"%{wording}%")
        conditions.append(column_map["text"].format(idx=len(binds)))
    return conditions, binds


async def load_request_feed(
    db_pool: asyncpg.Pool,
    *,
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 100,
) -> dict:
    """Filtered `agent_traces` rows with their session's user info, newest first.

    Args:
        db_pool: Shared asyncpg pool.
        user_email, user_role, department, session_id: Exact-match filters.
        text: Substring searched in the query and the answer.
        start, end: Inclusive ISO time bounds.
        limit: Maximum rows.

    Returns:
        `{"items": [...]}`.
    """
    column_map = {
        "user_email": "sessions.user_email",
        "user_role": "sessions.user_role",
        "department": "sessions.department",
        "session_id": "traces.session_id",
        "created_at": "traces.created_at",
        "text": "(traces.user_query ILIKE ${idx} OR traces.agent_response ILIKE ${idx})",
    }
    conditions, binds = _compose_shared_filters(
        column_map=column_map,
        caller_email=user_email,
        caller_duty=user_role,
        division=department,
        visit_ref=session_id,
        wording=text,
        begin=start,
        finish=end,
    )
    binds.append(limit)
    filter_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    async with db_pool.acquire() as link:
        db_rows = await link.fetch(
            f"""
            SELECT
              traces.request_id,
              traces.session_id,
              traces.user_query,
              traces.agent_response,
              traces.tools_used,
              traces.grounding_sources,
              traces.latency_ms,
              traces.created_at,
              sessions.user_email,
              sessions.user_role,
              sessions.department
            FROM agent_traces traces
            LEFT JOIN agent_sessions sessions ON sessions.session_id = traces.session_id
            {filter_sql}
            ORDER BY traces.created_at DESC
            LIMIT ${len(binds)}
            """,
            *binds,
        )
    return {
        "items": [
            {
                "request_id": db_row["request_id"],
                "session_id": db_row["session_id"],
                "user_query": db_row["user_query"],
                "agent_response": db_row["agent_response"],
                "tools_used": db_row["tools_used"] or [],
                "grounding_sources": db_row["grounding_sources"] or [],
                "latency_ms": db_row["latency_ms"],
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
                "user_email": db_row["user_email"],
                "user_role": db_row["user_role"],
                "department": db_row["department"],
            }
            for db_row in db_rows
        ]
    }


async def load_operation_feed(
    db_pool: asyncpg.Pool,
    *,
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    success: bool | None = None,
    limit: int = 100,
) -> dict:
    """Filtered `tool_call_logs` rows with their session's user info, newest first.

    Args:
        db_pool: Shared asyncpg pool.
        user_email, user_role, department, session_id: Exact-match filters.
        text: Substring searched in tool name, output summary and input JSON.
        start, end: Inclusive ISO time bounds.
        success: Filter on success/failure.
        limit: Maximum rows.

    Returns:
        `{"items": [...]}`.
    """
    column_map = {
        "user_email": "sessions.user_email",
        "user_role": "sessions.user_role",
        "department": "sessions.department",
        "session_id": "logs.session_id",
        "success": "logs.success",
        "created_at": "logs.created_at",
        "text": "(logs.tool_name ILIKE ${idx} OR logs.output_summary ILIKE ${idx} OR CAST(logs.input_json AS TEXT) ILIKE ${idx})",
    }
    conditions, binds = _compose_shared_filters(
        column_map=column_map,
        caller_email=user_email,
        caller_duty=user_role,
        division=department,
        visit_ref=session_id,
        wording=text,
        begin=start,
        finish=end,
        ok_flag=success,
    )
    binds.append(limit)
    filter_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    async with db_pool.acquire() as link:
        db_rows = await link.fetch(
            f"""
            SELECT
              logs.request_id,
              logs.session_id,
              logs.tool_name,
              logs.input_json,
              logs.output_summary,
              logs.success,
              logs.latency_ms,
              logs.error_message,
              logs.created_at,
              sessions.user_email,
              sessions.user_role,
              sessions.department
            FROM tool_call_logs logs
            LEFT JOIN agent_sessions sessions ON sessions.session_id = logs.session_id
            {filter_sql}
            ORDER BY logs.created_at DESC
            LIMIT ${len(binds)}
            """,
            *binds,
        )
    return {
        "items": [
            {
                "request_id": db_row["request_id"],
                "session_id": db_row["session_id"],
                "tool_name": db_row["tool_name"],
                "input_json": db_row["input_json"] or {},
                "output_summary": db_row["output_summary"],
                "success": db_row["success"],
                "latency_ms": db_row["latency_ms"],
                "error_message": db_row["error_message"],
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
                "user_email": db_row["user_email"],
                "user_role": db_row["user_role"],
                "department": db_row["department"],
            }
            for db_row in db_rows
        ]
    }


async def load_fault_feed(
    db_pool: asyncpg.Pool,
    *,
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 100,
) -> dict:
    """Filtered `error_logs` rows, newest first.

    Args:
        db_pool: Shared asyncpg pool.
        user_email, user_role, department, session_id: Exact-match filters.
        text: Substring searched in message, details and scope.
        start, end: Inclusive ISO time bounds.
        limit: Maximum rows.

    Returns:
        `{"items": [...]}`.
    """
    column_map = {
        "user_email": "logs.user_email",
        "user_role": "logs.user_role",
        "department": "logs.department",
        "session_id": "logs.session_id",
        "created_at": "logs.created_at",
        "text": "(logs.error_message ILIKE ${idx} OR CAST(logs.error_details AS TEXT) ILIKE ${idx} OR logs.error_scope ILIKE ${idx})",
    }
    conditions, binds = _compose_shared_filters(
        column_map=column_map,
        caller_email=user_email,
        caller_duty=user_role,
        division=department,
        visit_ref=session_id,
        wording=text,
        begin=start,
        finish=end,
    )
    binds.append(limit)
    filter_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    async with db_pool.acquire() as link:
        db_rows = await link.fetch(
            f"""
            SELECT
              logs.request_id,
              logs.session_id,
              logs.user_email,
              logs.user_role,
              logs.department,
              logs.error_scope,
              logs.error_message,
              logs.error_details,
              logs.created_at
            FROM error_logs logs
            {filter_sql}
            ORDER BY logs.created_at DESC
            LIMIT ${len(binds)}
            """,
            *binds,
        )
    return {
        "items": [
            {
                "request_id": db_row["request_id"],
                "session_id": db_row["session_id"],
                "user_email": db_row["user_email"],
                "user_role": db_row["user_role"],
                "department": db_row["department"],
                "error_scope": db_row["error_scope"],
                "error_message": db_row["error_message"],
                "error_details": db_row["error_details"] or {},
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
            }
            for db_row in db_rows
        ]
    }


async def load_visit_detail(
    db_pool: asyncpg.Pool,
    session_id: str,
) -> dict | None:
    """Everything stored for one session, for the admin session-detail view.

    Args:
        db_pool: Shared asyncpg pool.
        session_id: Session to load.

    Returns:
        `session`, `traces`, `tool_calls`, `llm_calls` and `errors`, or
        None when the session does not exist.
    """
    async with db_pool.acquire() as link:
        visit = await link.fetchrow(
            """
            SELECT
              sessions.session_id,
              sessions.user_email,
              sessions.user_role,
              sessions.department,
              sessions.started_at,
              sessions.ended_at,
              sessions.last_activity_at,
              EXTRACT(
                EPOCH FROM (COALESCE(sessions.ended_at, sessions.last_activity_at) - sessions.started_at)
              )::bigint AS duration_seconds,
              COALESCE(SUM(llm.total_tokens), 0)::bigint AS total_tokens,
              COALESCE(SUM(llm.cost_usd), 0)::numeric AS total_cost_usd,
              COUNT(llm.id)::int AS model_calls
            FROM agent_sessions sessions
            LEFT JOIN llm_call_logs llm ON llm.session_id = sessions.session_id
            WHERE sessions.session_id = $1
            GROUP BY sessions.session_id
            """,
            session_id,
        )
        if visit is None:
            return None
        trails = await link.fetch(
            """
            SELECT request_id, user_query, agent_response, tools_used, grounding_sources, latency_ms, created_at
            FROM agent_traces
            WHERE session_id = $1
            ORDER BY created_at DESC
            """,
            session_id,
        )
        operation_calls = await link.fetch(
            """
            SELECT request_id, tool_name, input_json, output_summary, success, latency_ms, error_message, created_at
            FROM tool_call_logs
            WHERE session_id = $1
            ORDER BY created_at DESC
            """,
            session_id,
        )
        engine_calls = await link.fetch(
            """
            SELECT request_id, model_name, purpose, input_tokens, output_tokens,
                   cache_creation_input_tokens, cache_read_input_tokens,
                   total_tokens, cost_usd, created_at
            FROM llm_call_logs
            WHERE session_id = $1
            ORDER BY created_at DESC
            """,
            session_id,
        )
        faults = await link.fetch(
            """
            SELECT request_id, error_scope, error_message, error_details, created_at
            FROM error_logs
            WHERE session_id = $1
            ORDER BY created_at DESC
            """,
            session_id,
        )

    return {
        "session": {
            "session_id": visit["session_id"],
            "user_email": visit["user_email"],
            "user_role": visit["user_role"],
            "department": visit["department"],
            "started_at": visit["started_at"].isoformat() if visit["started_at"] else None,
            "ended_at": visit["ended_at"].isoformat() if visit["ended_at"] else None,
            "last_activity_at": visit["last_activity_at"].isoformat() if visit["last_activity_at"] else None,
            "duration_seconds": int(visit["duration_seconds"] or 0),
            "total_tokens": int(visit["total_tokens"] or 0),
            "total_cost_usd": float(visit["total_cost_usd"] or 0),
            "model_calls": int(visit["model_calls"] or 0),
        },
        "traces": [
            {
                "request_id": db_row["request_id"],
                "user_query": db_row["user_query"],
                "agent_response": db_row["agent_response"],
                "tools_used": db_row["tools_used"] or [],
                "grounding_sources": db_row["grounding_sources"] or [],
                "latency_ms": db_row["latency_ms"],
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
            }
            for db_row in trails
        ],
        "tool_calls": [
            {
                "request_id": db_row["request_id"],
                "tool_name": db_row["tool_name"],
                "input_json": db_row["input_json"] or {},
                "output_summary": db_row["output_summary"],
                "success": db_row["success"],
                "latency_ms": db_row["latency_ms"],
                "error_message": db_row["error_message"],
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
            }
            for db_row in operation_calls
        ],
        "llm_calls": [
            {
                "request_id": db_row["request_id"],
                "model_name": db_row["model_name"],
                "purpose": db_row["purpose"],
                "input_tokens": db_row["input_tokens"],
                "output_tokens": db_row["output_tokens"],
                "cache_creation_input_tokens": db_row["cache_creation_input_tokens"],
                "cache_read_input_tokens": db_row["cache_read_input_tokens"],
                "total_tokens": db_row["total_tokens"],
                "cost_usd": float(db_row["cost_usd"] or 0),
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
            }
            for db_row in engine_calls
        ],
        "errors": [
            {
                "request_id": db_row["request_id"],
                "error_scope": db_row["error_scope"],
                "error_message": db_row["error_message"],
                "error_details": db_row["error_details"] or {},
                "created_at": db_row["created_at"].isoformat() if db_row["created_at"] else None,
            }
            for db_row in faults
        ],
    }
