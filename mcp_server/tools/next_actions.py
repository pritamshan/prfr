"""Tool handlers for next actions and issue writes: recommend a next action,
create (and assign) one, and change an issue's status.

`advise_next_step` uses the LLM-backed `NextStepAdvisor` when
one is passed in. The keyword-based logic in this module (`_categorise_ticket`,
`_compose_area_step`, `_compose_reasoning`) is the older fallback used when no
skill is supplied, for example in unit tests."""

from __future__ import annotations

import asyncpg

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.skills.recommend_next_action_skill import NextStepAdvisor

_PERMITTED_TICKET_STATES = {"Open", "Closed"}
from datetime import datetime

_PRESSING_LEVELS = {
    "Critical": "Critical",
    "High": "High",
    "Medium": "Medium",
    "Low": "Low",
}

_TEAM_STEWARDS = {
    "Quality Assurance": "qa-lead@prfr.example",
    "Logistics": "logistics@prfr.example",
    "Warehouse": "warehouse@prfr.example",
    "Fulfillment": "fulfillment@prfr.example",
    "Operations": "ops@prfr.example",
    "RFID Engineering": "rfid-team@prfr.example",
    "Compliance": "compliance@prfr.example",
    "Packaging": "packaging@prfr.example",
    "Production": "production@prfr.example",
}

_QUALITY_TERMS = {
    "stitch", "defect", "tear", "button", "shade", "damage", "moisture", "lining", "quality",
}
_SHIPPING_TERMS = {
    "shipment", "delivery", "port", "customs", "drayage", "manifest", "asn", "eta", "carrier",
    "pallet", "carton", "truck", "dock", "warehouse",
}
_ORDER_PRECISION_TERMS = {
    "size mix", "short-ship", "short ship", "count mismatch", "missing cartons", "incorrect",
    "reconcile", "allocation", "order",
}
_LABEL_TERMS = {
    "rfid", "barcode", "label", "translation", "care label", "compliance", "tag",
}


async def advise_next_step(
    issue_id: str,
    issue_summary: str,
    risk_level: str,
    missing_information: list[str] | None = None,
    db_pool: asyncpg.Pool | None = None,
    user_role: str | None = None,
    user_email: str | None = None,
    skill: RecommendNextActionSkill | None = None,
) -> dict:
    """Suggest the next operational action for an issue. Read-only, so every
    role may use it.

    With a `NextStepAdvisor`, the skill decides; otherwise the
    keyword-based fallback in this module is used.

    Args:
        issue_id: UUID of the issue.
        issue_summary: Short description of where the issue stands.
        risk_level: `Low`, `Medium`, `High` or `Critical`.
        missing_information: Gaps to mention in the action.
        db_pool: Shared asyncpg pool, used to load the issue.
        user_role: Not used (all roles allowed); kept for a uniform signature.
        user_email: Not used; same reason.
        skill: Optional LLM skill; the keyword fallback runs when omitted.

    Returns:
        `recommended_action`, `rationale`, `suggested_owner` and `urgency`.
    """
    ticket_context = await _fetch_ticket_context(issue_id, db_pool)
    if skill is not None:
        return await skill.run(ticket_context, issue_summary, risk_level, missing_information)
    pressing = _PRESSING_LEVELS.get(risk_level, "Medium")
    bucket = _categorise_ticket(ticket_context, issue_summary)
    steward = (
        ticket_context.get("assigned_to")
        or _TEAM_STEWARDS.get(ticket_context.get("owner_team", ""))
        or _backup_steward_for_bucket(bucket)
    )
    step = _compose_area_step(
        bucket=bucket,
        hazard_level=risk_level,
        ticket_context=ticket_context,
    )
    reasoning = _compose_reasoning(
        hazard_level=risk_level,
        bucket=bucket,
        ticket_digest=issue_summary,
        ticket_context=ticket_context,
    )
    if missing_information:
        step += f" First confirm: {', '.join(missing_information)}."
    return {
        "recommended_action": step,
        "rationale": reasoning,
        "suggested_owner": steward,
        "urgency": pressing,
    }


async def record_next_step(
    issue_id: str,
    action_text: str,
    rationale: str,
    assigned_to: str,
    due_at: str | None = None,
    db_pool: asyncpg.Pool | None = None,
    created_by: str = "system",
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Insert a new, assigned next action for an issue (admins only, via RBAC upstream).

    Args:
        issue_id: UUID of the issue.
        action_text: What should be done.
        rationale: Why it is needed.
        assigned_to: Assignee email or name.
        due_at: Optional ISO 8601 datetime; an unparseable value just means no due date.
        db_pool: Shared asyncpg pool.
        created_by: Who or what created the record.
        user_role: Not used here (RBAC already ran); kept for a uniform signature.
        user_email: Not used here; same reason.

    Returns:
        `next_action_id`, `status` and a `confirmation` message.
    """
    deadline = None
    if due_at:
        try:
            deadline = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
        except ValueError:
            deadline = None

    async with db_pool.acquire() as link:
        db_row = await link.fetchrow(
            """
            INSERT INTO next_actions (issue_id, action_text, rationale, status, created_by, assigned_to, due_at)
            VALUES ($1::uuid, $2, $3, 'Pending', $4, $5, $6)
            RETURNING id::text AS next_action_id
            """,
            issue_id, action_text, rationale, created_by, assigned_to, deadline,
        )
    return {
        "next_action_id": db_row["next_action_id"],
        "status": "Created",
        "confirmation": f"Created next action and assigned it to {assigned_to}.",
    }


async def set_ticket_state(
    issue_id: str,
    new_status: str,
    update_note: str,
    db_pool: asyncpg.Pool | None = None,
    author: str = "system",
    author_role: str = "support_user",
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Set an issue's status and record a status_change note (support or admin).

    Args:
        issue_id: UUID of the issue.
        new_status: `Open` or `Closed`.
        update_note: Reason for the change, saved in `issue_updates`.
        db_pool: Shared asyncpg pool.
        author: Who made the change.
        author_role: The author's role, saved with the note.
        user_role: Not used here (RBAC already ran); kept for a uniform signature.
        user_email: Not used here; same reason.

    Returns:
        Confirmation with the new status, or an `error` for an invalid status.
    """
    if new_status not in _PERMITTED_TICKET_STATES:
        return {
            "error": "Issue status must be either 'Open' or 'Closed'.",
            "allowed_statuses": sorted(_PERMITTED_TICKET_STATES),
        }

    async with db_pool.acquire() as link:
        await link.execute(
            """
            UPDATE issues
            SET status = $1,
                updated_at = now(),
                closed_at = CASE WHEN $1 = 'Closed' THEN now() ELSE NULL END
            WHERE id = $2::uuid
            """,
            new_status, issue_id,
        )
        await link.execute(
            """
            INSERT INTO issue_updates (issue_id, author, author_role, update_type, content)
            VALUES ($1::uuid, $2, $3, 'status_change', $4)
            """,
            issue_id, author, author_role, update_note,
        )
    return {
        "issue_id": issue_id,
        "new_status": new_status,
        "updated": True,
        "confirmation": f"Issue status updated to {new_status}.",
    }


async def _fetch_ticket_context(ticket_ref: str, pool_ref: asyncpg.Pool | None) -> dict:
    """Load the issue fields and customer name a recommendation needs.

    Args:
        ticket_ref: UUID of the issue.
        pool_ref: Shared asyncpg pool; None returns {} (used by tests that skip the DB).

    Returns:
        Issue and customer fields, or {} when the issue is not found.
    """
    if pool_ref is None:
        return {}
    async with pool_ref.acquire() as link:
        db_row = await link.fetchrow(
            """
            SELECT issues.id::text AS issue_id, issues.title, issues.description, issues.owner_team,
                   issues.assigned_to, issues.status, issues.severity, issues.priority,
                   customers.name AS customer_name
            FROM issues
            JOIN customers ON customers.id = issues.customer_id
            WHERE issues.id = $1::uuid
            """,
            ticket_ref,
        )
    return dict(db_row) if db_row else {}
