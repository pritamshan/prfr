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


def _compose_ticket_list(operation_outcomes: list[OperationOutcome], tidy_verdict: str) -> DisplayBundle | None:
    """`open_tickets_for_client` / `list_every_open_ticket` → an issue list (or None)."""
    outcome = _locate_outcome(operation_outcomes, "get_open_issues") or _locate_outcome(operation_outcomes, "get_all_open_issues")
    if not outcome:
        return None
    tickets = outcome.get("issues")
    if not isinstance(tickets, list):
        return None
    # Name the customer in the title only if every issue belongs to that one
    # customer; a mixed list is titled as a cross-account list.
    client_names = {ticket.get("customer_name") for ticket in tickets if ticket.get("customer_name")}
    client_name = next(
        (ticket.get("customer_name") for ticket in tickets if ticket.get("customer_name")),
        None,
    )
    return {
        "mode": "issue_list",
        "title": f"Open issues for {client_name}" if client_name and len(client_names) == 1 else "All open issues",
        "summary": tidy_verdict,
        "items": [
            {
                "primary": ticket.get("title", "Untitled issue"),
                "customer_name": ticket.get("customer_name"),
                "severity": ticket.get("severity"),
                "priority": ticket.get("priority"),
                "status": ticket.get("status"),
                "assigned_to": ticket.get("assigned_to"),
                "owner_team": ticket.get("owner_team"),
                "sla_due_at": ticket.get("sla_due_at"),
                "updated_at": ticket.get("updated_at"),
                "source_id": ticket.get("issue_id"),
            }
            for ticket in tickets
        ],
    }


def _compose_ticket_timeline(
    operation_outcomes: list[OperationOutcome],
    tidy_verdict: str,
) -> DisplayBundle | None:
    """`ticket_timeline` → a timeline of updates (or None)."""
    outcome = _locate_outcome(operation_outcomes, "get_issue_history")
    if not outcome:
        return None
    changes = outcome.get("updates")
    if not isinstance(changes, list):
        return None
    return {
        "mode": "issue_history",
        "title": "Issue history",
        "summary": tidy_verdict,
        "items": [
            {
                "timestamp": change.get("created_at"),
                "author": change.get("author"),
                "author_role": change.get("author_role"),
                "update_type": change.get("update_type"),
                "content": change.get("content"),
                "source_id": change.get("update_id"),
            }
            for change in changes
        ],
    }


def _compose_change_receipt(
    operation_outcomes: list[OperationOutcome],
    tidy_verdict: str,
) -> DisplayBundle | None:
    """A successful write tool → a confirmation card (or None).

    The summary is the answer text, falling back to the tool's own
    `confirmation` message.
    """
    for operation_name in _MUTATING_OPERATIONS:
        outcome = _locate_outcome(operation_outcomes, operation_name)
        if not outcome or outcome.get("error"):
            continue
        attrs = []
        for tag, slot_key in (
            ("Status", "new_status"),
            ("Next action ID", "next_action_id"),
            ("Customer", "name"),
            ("Contract", "contract_status"),
            ("Region", "region"),
            ("Renewal", "renewal_date"),
            ("Account owner", "account_owner"),
        ):
            datum = outcome.get(slot_key)
            if datum:
                attrs.append({"label": tag, "value": datum})
        return {
            "mode": "write_confirmation",
            "title": "Update completed" if outcome.get("updated") else "Write completed",
            "summary": tidy_verdict or outcome.get("confirmation"),
            "fields": attrs,
        }
    return None


def _locate_outcome(operation_outcomes: list[OperationOutcome], operation_name: str) -> dict[str, Any] | None:
    """Latest result of `tool_name` if it is a dict; None if not called (or not a dict)."""
    for element in reversed(operation_outcomes):
        if element.get("tool_name") == operation_name:
            outcome = element.get("result")
            if isinstance(outcome, dict):
                return outcome
            return None
    return None


def _drop_sources_block(verdict: str) -> str:
    """Drop a "Sources: ..." line and everything after it from the answer.

    The UI already shows source IDs from structured data, so a prose
    "Sources:" section would be repeated.
    """
    wording = (verdict or "").strip()
    if not wording:
        return ""

    text_lines = wording.splitlines()
    retained: list[str] = []
    skipping = False
    for text_line in text_lines:
        if text_line.strip().lower().startswith("sources:"):
            skipping = True
        if not skipping:
            retained.append(text_line)
    return "\n".join(retained).strip()
