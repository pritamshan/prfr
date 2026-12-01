"""HTTP endpoints for prfr: login passthrough to Keycloak, the chat turn,
session activity, and the admin observability views."""

import time
import uuid
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from app.auth.keycloak import CallerIdentity, resolve_caller
from app.observability.logging import (
    division_for_role,
    mark_visit_ended,
    upsert_visit,
    load_fault_feed,
    load_request_feed,
    load_visit_detail,
    load_operation_feed,
    load_usage_overview,
    log_http_call,
    save_fault,
    save_turn_trace,
)
from app.config import config_values
import os

api_routes = APIRouter()

_PAGE_FILE = os.path.join(os.path.dirname(__file__), "..", "static", "index.html")


class ConversePayload(BaseModel):
    message: str
    session_id: str


class SignInPayload(BaseModel):
    username: str
    password: str


class RenewPayload(BaseModel):
    refresh_token: str


class CloseVisitPayload(BaseModel):
    session_id: str


@api_routes.get("/")
async def serve_page():
    """Return the single-page web UI."""
    return FileResponse(_PAGE_FILE)


@api_routes.post("/auth/token")
async def sign_in(body: SignInPayload, request: Request):
    """Log in: forward username/password to Keycloak's password grant.

    Args:
        body: `username` and `password`.
        request: Gives access to the shared `db_pool` for error logging.

    Returns:
        Keycloak's token JSON unchanged.
    """
    address = f"{config_values.keycloak_url}/realms/{config_values.keycloak_realm}/protocol/openid-connect/token"
    async with httpx.AsyncClient() as http_client:
        raw_reply = await http_client.post(address, data={
            "grant_type": "password",
            "client_id": config_values.keycloak_client_id,
            "client_secret": config_values.keycloak_client_secret,
            "username": body.username,
            "password": body.password,
        }, timeout=10)
    if raw_reply.status_code != 200:
        await save_fault(
            db_pool=request.app.state.db_pool,
            user_email=body.username,
            error_scope="auth",
            error_message="Invalid credentials",
            error_details={"status_code": raw_reply.status_code},
        )
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return raw_reply.json()


@api_routes.post("/auth/refresh")
async def renew_tokens(body: RenewPayload, request: Request):
    """Swap a refresh token for fresh tokens through Keycloak.

    Args:
        body: Contains `refresh_token`.
        request: Gives access to the shared `db_pool` for error logging.

    Returns:
        Keycloak's token JSON unchanged.
    """
    address = f"{config_values.keycloak_url}/realms/{config_values.keycloak_realm}/protocol/openid-connect/token"
    async with httpx.AsyncClient() as http_client:
        raw_reply = await http_client.post(address, data={
            "grant_type": "refresh_token",
            "client_id": config_values.keycloak_client_id,
            "client_secret": config_values.keycloak_client_secret,
            "refresh_token": body.refresh_token,
        }, timeout=10)
    if raw_reply.status_code != 200:
        await save_fault(
            db_pool=request.app.state.db_pool,
            error_scope="auth",
            error_message="Session refresh failed",
            error_details={"status_code": raw_reply.status_code},
        )
        raise HTTPException(status_code=401, detail="Session expired")
    return raw_reply.json()


@api_routes.get("/health")
async def liveness():
    """Simple liveness probe."""
    return {"status": "ok"}


@api_routes.get("/me")
async def whoami(user: CallerIdentity = Depends(resolve_caller)):
    """Return the logged-in user's email and role."""
    return {"email": user.email, "role": user.role}


@api_routes.post("/sessions/end")
async def finish_visit(
    body: CloseVisitPayload,
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
):
    """Close a session: stamp it ended in Postgres, then drop its Redis keys.

    Args:
        body: Contains the `session_id` to close.
        request: Gives access to `db_pool` and `redis_store`.
        user: The caller; only their own session is ended in Postgres.

    Returns:
        `{"status": "ended", "session_id": ...}`.
    """
    await mark_visit_ended(request.app.state.db_pool, session_id=body.session_id, user_id=user.id)
    await request.app.state.redis_store.purge_visit(body.session_id)
    return {"status": "ended", "session_id": body.session_id}


@api_routes.get("/sessions/{session_id}/activity")
async def visit_feed(
    session_id: str,
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
):
    """Return the caller's question/answer feed for one session.

    Args:
        session_id: Session to read.
        request: Gives access to `redis_store`.
        user: The caller; only their own sessions are visible.

    Raises:
        HTTPException: 404 when there are no entries and no session metadata.
    """
    session_cache = request.app.state.redis_store
    records = await session_cache.read_feed(session_id, user_id=user.id)
    if not records:
        header = await session_cache.read_header(session_id, user_id=user.id)
        if header is None:
            raise HTTPException(status_code=404, detail="Session activity not found")
    return {"session_id": session_id, "entries": records}


@api_routes.get("/admin/agent-usage")
async def admin_usage_overview(
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
):
    """Admins only: totals and per-session token/cost usage.

    Raises:
        HTTPException: 403 for non-admins.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return await load_usage_overview(request.app.state.db_pool)


@api_routes.get("/admin/observability/requests")
async def admin_request_feed(
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 100,
):
    """Admins only: filterable list of stored agent request traces.

    Query filters: user email, role, department, session, free text over
    query/answer, ISO start/end timestamps (inclusive), and a row limit.

    Raises:
        HTTPException: 403 for non-admins.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return await load_request_feed(
        request.app.state.db_pool,
        user_email=user_email,
        user_role=user_role,
        department=department,
        session_id=session_id,
        text=text,
        start=start,
        end=end,
        limit=limit,
    )


@api_routes.get("/admin/observability/tool-calls")
async def admin_operation_feed(
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    success: bool | None = None,
    limit: int = 100,
):
    """Admins only: filterable list of stored tool-call logs.

    Same filters as the requests view, plus `success` (true/false).

    Raises:
        HTTPException: 403 for non-admins.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return await load_operation_feed(
        request.app.state.db_pool,
        user_email=user_email,
        user_role=user_role,
        department=department,
        session_id=session_id,
        text=text,
        start=start,
        end=end,
        success=success,
        limit=limit,
    )


@api_routes.get("/admin/observability/errors")
async def admin_fault_feed(
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
    user_email: str | None = None,
    user_role: str | None = None,
    department: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 100,
):
    """Admins only: filterable list of stored error logs.

    Free text searches the error message, details and scope.

    Raises:
        HTTPException: 403 for non-admins.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return await load_fault_feed(
        request.app.state.db_pool,
        user_email=user_email,
        user_role=user_role,
        department=department,
        session_id=session_id,
        text=text,
        start=start,
        end=end,
        limit=limit,
    )


@api_routes.get("/admin/observability/sessions/{session_id}")
async def admin_visit_detail(
    session_id: str,
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
):
    """Admins only: everything stored for one session (requests, tool calls,
    LLM usage and errors).

    Raises:
        HTTPException: 403 for non-admins, 404 when the session does not exist.
    """
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    specifics = await load_visit_detail(request.app.state.db_pool, session_id)
    if specifics is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return specifics


@api_routes.post("/chat")
async def converse(
    body: ConversePayload,
    request: Request,
    user: CallerIdentity = Depends(resolve_caller),
):
    """Handle one chat turn.

    Steps: make sure the session row exists, refresh Redis session state,
    load compact history, run the agent, store the exchange in Redis, then
    log the request and persist its trace.

    Returns:
        `request_id`, `answer`, `risk_level`, `tools_used`, `sources_used`,
        `latency_ms` and `render_payload`.

    Raises:
        HTTPException: 500 if anything in the agent/Redis step fails; the
        failure is first saved as an error row and logged.
    """
    assistant = request.app.state.agent
    session_cache = request.app.state.redis_store
    pool_ref = request.app.state.db_pool
    begun_at = time.monotonic()
    fault_req_ref = str(uuid.uuid4())

    await upsert_visit(
        db_pool=pool_ref,
        session_id=body.session_id,
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
    )

    try:
        await session_cache.refresh_visit(
            body.session_id,
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
        )
        timeline = await session_cache.read_memory(body.session_id, user_id=user.id)
        reply = await assistant.run(
            user_query=body.message,
            user=user,
            session_context={},
            session_id=body.session_id,
            history=timeline,
        )
        await session_cache.record_exchange(
            body.session_id,
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            user_query=body.message,
            agent_response=reply.answer,
            risk_level=reply.risk_level,
            tools_used=reply.tools_used,
            sources_used=reply.sources_used,
            latency_ms=reply.latency_ms,
            render_payload=reply.render_payload,
        )
    except Exception as err:
        await save_fault(
            db_pool=pool_ref,
            session_id=body.session_id,
            request_id=fault_req_ref,
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            department=division_for_role(user.role),
            error_scope="api",
            error_message=str(err),
            error_details={"route": "/chat"},
        )
        log_http_call(
            request_id=fault_req_ref,
            session_id=body.session_id,
            user_id=user.id,
            user_role=user.role,
            query=body.message,
            started_at=begun_at,
            success=False,
        )
        raise HTTPException(status_code=500, detail="The assistant could not complete your request.")

    log_http_call(
        request_id=reply.request_id,
        session_id=body.session_id,
        user_id=user.id,
        user_role=user.role,
        query=body.message,
        started_at=begun_at,
        success=True,
    )

    await save_turn_trace(
        db_pool=pool_ref,
        session_id=body.session_id,
        request_id=reply.request_id,
        user_id=user.id,
        user_query=body.message,
        agent_response=reply.answer,
        tools_used=reply.tools_used,
        role_checked=user.role,
        grounding_sources=reply.sources_used,
        latency_ms=reply.latency_ms,
    )

    return {
        "request_id": reply.request_id,
        "answer": reply.answer,
        "risk_level": reply.risk_level,
        "tools_used": reply.tools_used,
        "sources_used": reply.sources_used,
        "latency_ms": reply.latency_ms,
        "render_payload": reply.render_payload,
    }
