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


def _categorise_ticket(ticket_context: dict, ticket_digest: str) -> str:
    """Put an issue into one domain for the fallback recommendation.

    Title, description, summary and owner team are joined into one
    lower-case string and checked against each domain's keywords, with the
    owner team as an alternative signal. Domains are tried in the order
    quality → logistics → order_accuracy → labeling; the first hit wins.

    Args:
        ticket_context: Issue fields (`owner_team`, `title`, `description`).
        ticket_digest: Short description of where the issue stands.

    Returns:
        `quality`, `logistics`, `order_accuracy`, `labeling`, or `general`.
    """
    steward_team = (ticket_context.get("owner_team") or "").lower()
    merged = " ".join(
        filter(
            None,
            [
                ticket_context.get("title"),
                ticket_context.get("description"),
                ticket_digest,
                steward_team,
            ],
        )
    ).lower()

    if steward_team in {"quality assurance", "production"} or _mentions_any(merged, _QUALITY_TERMS):
        return "quality"
    if steward_team in {"logistics", "warehouse", "fulfillment"} or _mentions_any(merged, _SHIPPING_TERMS):
        return "logistics"
    if steward_team in {"operations"} or _mentions_any(merged, _ORDER_PRECISION_TERMS):
        return "order_accuracy"
    if steward_team in {"rfid engineering", "compliance", "packaging"} or _mentions_any(merged, _LABEL_TERMS):
        return "labeling"
    return "general"


def _mentions_any(wording: str, term_set: set[str]) -> bool:
    """True when any keyword occurs inside `text`."""
    return any(term in wording for term in term_set)


def _backup_steward_for_bucket(bucket: str) -> str:
    """Default owner email for a domain from `_categorise_ticket`.

    Args:
        bucket: The classified domain.

    Returns:
        The fallback owner's email.
    """
    backup = {
        "quality": "qa-lead@prfr.example",
        "logistics": "logistics@prfr.example",
        "order_accuracy": "ops@prfr.example",
        "labeling": "compliance@prfr.example",
        "general": "support-manager@prfr.example",
    }
    return backup[bucket]


def _compose_area_step(*, bucket: str, hazard_level: str, ticket_context: dict) -> str:
    """Write the fallback's recommended action for a domain.

    Args:
        bucket: The classified domain.
        hazard_level: `Low`/`Medium`/`High`/`Critical`; sets the time window in the text.
        ticket_context: Issue fields (`customer_name`, `title`).

    Returns:
        The recommended action sentence.
    """
    client = ticket_context.get("customer_name", "the customer")
    heading = ticket_context.get("title", "this issue")
    # Time window added to the action, by risk level.
    gravity_span_text = {
        "Critical": "within 1 hour",
        "High": "within 4 hours",
        "Medium": "within 1 business day",
        "Low": "within 3 business days",
    }.get(hazard_level, "within 1 business day")

    if bucket == "quality":
        return (
            f"Contain {heading} for {client}: quarantine remaining inventory or supplier lots, "
            f"confirm impacted units and stores, and approve a repair, replacement, or pullback plan {gravity_span_text}."
        )
    if bucket == "logistics":
        return (
            f"Recover the shipment flow for {client}: reconcile carrier and warehouse status, "
            f"restore missing paperwork or ETA clarity, and send the customer a revised delivery window {gravity_span_text}."
        )
    if bucket == "order_accuracy":
        return (
            f"Reconcile the order details for {client}: confirm the exact SKU, carton, or size variance, "
            f"decide whether this is a pick error or short-ship, and issue a corrected allocation or reshipment plan {gravity_span_text}."
        )
    if bucket == "labeling":
        return (
            f"Stop further intake or shipment tied to {heading}, verify which SKUs are affected, "
            f"and approve a relabel, re-tag, or barcode correction plan for {client} {gravity_span_text}."
        )
    return (
        f"Confirm the operational owner for {heading}, lock the next customer-facing milestone, "
        f"and provide {client} with a concrete recovery update {gravity_span_text}."
    )


def _compose_reasoning(
    *,
    hazard_level: str,
    bucket: str,
    ticket_digest: str,
    ticket_context: dict,
) -> str:
    """Write the fallback's short explanation of why the action matters.

    Args:
        hazard_level: `Low`/`Medium`/`High`/`Critical`.
        bucket: The classified domain.
        ticket_digest: Issue summary; its first 180 characters are appended.
        ticket_context: Issue fields (`customer_name`, `title`).

    Returns:
        The rationale text.
    """
    client = ticket_context.get("customer_name", "the customer")
    heading = ticket_context.get("title", "this issue")
    bucket_cause = {
        "quality": "This is a product-quality problem that can spread across more inventory if stock is not contained quickly.",
        "logistics": "This is a delivery and flow problem that can block inbound planning and store allocation.",
        "order_accuracy": "This is an order-accuracy problem that needs quantified variance before the recovery plan is credible.",
        "labeling": "This is a labeling or scan-readiness problem that can block compliant intake and downstream sell-through.",
        "general": "This needs a concrete operational recovery plan rather than a generic status update.",
    }[bucket]
    digest_snippet = ticket_digest.strip()[:180]
    if digest_snippet and not digest_snippet.endswith("."):
        digest_snippet += "."
    return (
        f"Risk level is {hazard_level} for {client} on '{heading}'. "
        f"{bucket_cause} "
        f"{digest_snippet}".strip()
    )
