"""LLM skill that proposes a next action for one issue. Its domain prompt is
loaded from advise_next_step.md next to this file."""

import json
from pathlib import Path

from app.agent.model_manager import EngineGateway

_ADVISOR_PROMPT = (Path(__file__).parent / "recommend_next_action.md").read_text(encoding="utf-8")

# Default owner per classified domain, used when the model leaves
# suggested_owner empty.
_AREA_BACKUP_STEWARDS = {
    "quality": "qa-lead@prfr.example",
    "logistics": "logistics@prfr.example",
    "order_accuracy": "ops@prfr.example",
    "labeling": "compliance@prfr.example",
    "general": "support-manager@prfr.example",
}


class NextStepAdvisor:
    """Asks the model (with the advise_next_step.md system prompt) for a
    JSON recommendation and turns it into a dict."""

    def __init__(self, model_manager: EngineGateway):
        """Keep the shared model wrapper.

        Args:
            model_manager: Used to make the skill's model call.
        """
        self._engine = model_manager

    async def run(
        self,
        issue_context: dict,
        issue_summary: str,
        risk_level: str,
        missing_information: list[str] | None = None,
    ) -> dict:
        """Produce a next-action recommendation for one issue.

        Args:
            issue_context: Issue fields (title, description, owner_team,
                assigned_to, severity, customer_name).
            issue_summary: Short description of where the issue stands.
            risk_level: The issue's risk level.
            missing_information: Gaps in the context, if known.

        Returns:
            Dict with `recommended_action`, `rationale`, `suggested_owner`
            and `urgency`. If the model's reply is not valid JSON, the raw
            text becomes the action and a default owner is used.
        """
        caller_note = _compose_advisor_input(issue_context, issue_summary, risk_level, missing_information)
        reply = await self._engine.generate(
            messages=[{"role": "user", "content": caller_note}],
            system=_ADVISOR_PROMPT,
            max_tokens=512,
        )
        wording = next((chunk_item.text for chunk_item in reply.content if chunk_item.type == "text"), "")
        try:
            decoded = json.loads(wording)
        except (ValueError, TypeError):
            return {
                "recommended_action": wording,
                "rationale": "",
                "suggested_owner": issue_context.get("assigned_to") or "support-manager@prfr.example",
                "urgency": risk_level,
            }
        area = decoded.get("domain", "general")
        return {
            "recommended_action": decoded.get("recommended_action", ""),
            "rationale": decoded.get("rationale", ""),
            "suggested_owner": decoded.get("suggested_owner") or _AREA_BACKUP_STEWARDS.get(area, "support-manager@prfr.example"),
            "urgency": decoded.get("urgency", risk_level),
        }


def _compose_advisor_input(
    ticket_context: dict,
    ticket_digest: str,
    hazard_level: str,
    absent_information: list[str] | None,
) -> str:
    """Render the issue context as `key: value` lines for the model.

    Args:
        ticket_context: Issue fields (title, description, owner_team,
            assigned_to, severity, customer_name).
        ticket_digest: Short description of where the issue stands.
        hazard_level: The issue's risk level.
        absent_information: Gaps in the context, if known.

    Returns:
        The user message text, one field per line.
    """
    return "\n".join([
        f"issue_title: {ticket_context.get('title', '')}",
        f"issue_description: {ticket_context.get('description', '')}",
        f"owner_team: {ticket_context.get('owner_team', '')}",
        f"assigned_to: {ticket_context.get('assigned_to', '')}",
        f"severity: {ticket_context.get('severity', '')}",
        f"risk_level: {hazard_level}",
        f"customer_name: {ticket_context.get('customer_name', '')}",
        f"issue_summary: {ticket_digest}",
        f"missing_information: {', '.join(absent_information) if absent_information else 'none'}",
    ])
