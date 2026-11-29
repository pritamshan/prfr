"""Shapes the agent's reply for the UI: cleans the answer text and, from the
raw tool results, builds an optional `render_payload` that the page shows as
a name list, entity card, issue list, history timeline or write confirmation."""

from __future__ import annotations

from typing import Any


DisplayBundle = dict[str, Any]
OperationOutcome = dict[str, Any]

_MUTATING_OPERATIONS = {"update_issue_status", "create_next_action", "update_customer_profile"}


def render_reply(
    *,
    answer: str,
    tools_used: list[str],
    tool_results: list[OperationOutcome],
    sources_used: list[str],
) -> tuple[str, DisplayBundle | None]:
    """Return the cleaned answer and, when it fits, a structured UI payload.

    Args:
        answer: The model's raw answer for this turn.
        tools_used: Tools called this turn, in order.
        tool_results: `{tool_name, result}` envelopes captured this turn.
        sources_used: Customer/issue IDs that grounded the answer.

    Returns:
        (clean answer, payload or None). No payload is produced when no tool
        returned anything, or when `advise_next_step` was used
        (recommendations are not list-shaped).
    """
    tidy_verdict = _drop_sources_block(answer) if sources_used else answer.strip()

    if not tool_results:
        return tidy_verdict, None

    if any(operation_name == "recommend_next_action" for operation_name in tools_used):
        return tidy_verdict, None

    # Each builder returns None when its tool did not run, so the first
    # non-None shape in this priority order wins.
    bundle = (
        _compose_change_receipt(tool_results, tidy_verdict)
        or _compose_ticket_timeline(tool_results, tidy_verdict)
        or _compose_ticket_list(tool_results, tidy_verdict)
        or _compose_client_cards(tool_results, tidy_verdict)
        or _compose_assigned_clients(tool_results)
    )
    return tidy_verdict, bundle


def _compose_assigned_clients(operation_outcomes: list[OperationOutcome]) -> DisplayBundle | None:
    """`my_clients` → a plain list of customer names (or None)."""
    outcome = _locate_outcome(operation_outcomes, "list_assigned_customers")
    if not outcome:
        return None
    clients = outcome.get("customers")
    if not isinstance(clients, list):
        return None
    return {
        "mode": "name_list",
        "title": "Assigned customers",
        "items": [
            {
                "primary": client.get("name", "Unknown customer"),
                "source_id": client.get("customer_id"),
            }
            for client in clients
        ],
    }


def _compose_client_cards(
    operation_outcomes: list[OperationOutcome],
    tidy_verdict: str,
) -> DisplayBundle | None:
    """Customer search/profile/context results → an entity list (or None).

    `find_clients` wins (several light matches). Otherwise a single
    detailed card is built from `client_dossier` or
    `client_routing_card`.
    """
    find_outcome = _locate_outcome(operation_outcomes, "search_customers")
    if find_outcome and isinstance(find_outcome.get("matches"), list):
        hits = find_outcome["matches"]
        if not hits:
            return {
                "mode": "entity_list",
                "title": "Matching customers",
                "summary": find_outcome.get("message") or tidy_verdict or "No matching customers found.",
                "items": [],
            }
        return {
            "mode": "entity_list",
            "title": "Matching customers",
            "summary": tidy_verdict or (find_outcome.get("message") if len(hits) != 1 else None),
            "items": [
                {
                    "primary": hit.get("name", "Unknown customer"),
                    "source_id": hit.get("customer_id"),
                }
                for hit in hits
            ],
        }

    for operation_name in ("get_customer_profile", "get_customer_issue_context"):
        outcome = _locate_outcome(operation_outcomes, operation_name)
        if outcome and not outcome.get("error") and outcome.get("customer_id"):
            attrs = []
            for tag, slot_key in (
                ("Tier", "tier"),
                ("Industry", "industry"),
                ("Region", "region"),
                ("Contract", "contract_status"),
                ("Renewal", "renewal_date"),
                ("Account owner", "account_owner"),
            ):
                datum = outcome.get(slot_key)
                if datum:
                    attrs.append({"label": tag, "value": datum})
            return {
                "mode": "entity_list",
                "title": outcome.get("name", "Customer details"),
                "summary": tidy_verdict,
                "items": [
                    {
                        "primary": outcome.get("name", "Customer"),
                        "secondary": None,
                        "fields": attrs,
                        "source_id": outcome.get("customer_id"),
                    }
                ],
            }
    return None
