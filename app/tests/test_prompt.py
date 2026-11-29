"""System prompt contract: role/email are filled in and the tool guidance
matches the request-shaped rules."""

from app.agent.prompts import compose_guidance


def test_prompt_uses_request_shaped_tool_guidance():
    instructions = compose_guidance("sales_user", "kate@prfr.example")

    assert "use list_assigned_customers" in instructions
    assert "Choose tools from the user's actual request." in instructions
    assert "Do not automatically turn issue-list or account-list requests into executive summaries." in instructions
    assert "call search_customers first" in instructions


def test_admin_prompt_mentions_all_open_issues_tool():
    instructions = compose_guidance("admin", "james@prfr.example")

    assert "use get_all_open_issues" in instructions


def test_prompt_mentions_open_closed_status_model():
    instructions = compose_guidance("support_user", "jack@prfr.example")

    assert "only 'Open' or 'Closed' are valid statuses" in instructions


def test_prompt_no_longer_mentions_query_intent():
    instructions = compose_guidance("admin", "james@prfr.example")

    assert "Query intent" not in instructions
    assert "classified query intent" not in instructions
