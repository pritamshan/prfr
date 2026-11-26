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
