"""Shaping of the UI render payload from answers and tool results."""

from app.agent.presentation import render_reply


def test_shapes_assigned_customers_into_name_list():
    verdict, bundle = render_reply(
        answer="Here are your customers.\n\nSources: c1, c2",
        tools_used=["list_assigned_customers"],
        tool_results=[
            {
                "tool_name": "list_assigned_customers",
                "result": {
                    "customers": [
                        {"customer_id": "c1", "name": "Test Customer A"},
                        {"customer_id": "c2", "name": "Test Customer B"},
                    ]
                },
            }
        ],
        sources_used=["c1", "c2"],
    )

    assert verdict == "Here are your customers."
    assert bundle["mode"] == "name_list"
    assert [element["primary"] for element in bundle["items"]] == [
        "Test Customer A",
        "Test Customer B",
    ]


def test_shapes_open_issues_into_issue_list():
    verdict, bundle = render_reply(
        answer="Here are the open issues.",
        tools_used=["get_customer_profile", "get_open_issues"],
        tool_results=[
            {
                "tool_name": "get_customer_profile",
                "result": {"customer_id": "c1", "name": "Test Customer A"},
            },
            {
                "tool_name": "get_open_issues",
                "result": {
                    "issues": [
                        {
                            "issue_id": "i1",
                            "title": "Login outage",
                            "severity": "Critical",
                            "priority": "P1",
                            "status": "Open",
                            "customer_name": "Test Customer A",
                        }
                    ]
                },
            },
        ],
        sources_used=["c1", "i1"],
    )

    assert bundle["mode"] == "issue_list"
    assert bundle["title"] == "Open issues for Test Customer A"
    assert bundle["summary"] == "Here are the open issues."


def test_shapes_all_open_issues_into_cross_customer_issue_list():
    verdict, bundle = render_reply(
        answer="Here are all open issues.",
        tools_used=["get_all_open_issues"],
        tool_results=[
            {
                "tool_name": "get_all_open_issues",
                "result": {
                    "issues": [
                        {"issue_id": "i1", "title": "Stitching defects", "customer_name": "Test Customer A"},
                        {"issue_id": "i2", "title": "Missing ASN", "customer_name": "Test Customer B"},
                    ]
                },
            }
        ],
        sources_used=["i1", "i2"],
    )

    assert bundle["mode"] == "issue_list"
    assert bundle["title"] == "All open issues"
    assert bundle["items"][0]["customer_name"] == "Test Customer A"


def test_empty_customer_search_keeps_useful_message():
    verdict, bundle = render_reply(
        answer="",
        tools_used=["search_customers"],
        tool_results=[
            {
                "tool_name": "search_customers",
                "result": {"matches": [], "message": "No clients found matching 'Customer Test'"},
            }
        ],
        sources_used=[],
    )

    assert verdict == ""
    assert bundle["mode"] == "entity_list"
    assert bundle["summary"] == "No clients found matching 'Customer Test'"
    assert bundle["items"] == []


def test_write_confirmation_is_shaped_structurally():
    verdict, bundle = render_reply(
        answer="Issue status updated to Closed.\nSources: i1",
        tools_used=["update_issue_status"],
        tool_results=[
            {
                "tool_name": "update_issue_status",
                "result": {
                    "issue_id": "i1",
                    "new_status": "Closed",
                    "updated": True,
                    "confirmation": "Issue status updated to Closed.",
                },
            }
        ],
        sources_used=["i1"],
    )

    assert verdict == "Issue status updated to Closed."
    assert bundle["mode"] == "write_confirmation"
    assert bundle["fields"] == [{"label": "Status", "value": "Closed"}]


def test_recommendation_stays_narrative_first():
    verdict, bundle = render_reply(
        answer="Escalate immediately to engineering lead.",
        tools_used=["recommend_next_action"],
        tool_results=[
            {
                "tool_name": "recommend_next_action",
                "result": {"recommended_action": "Escalate immediately"},
            }
        ],
        sources_used=[],
    )

    assert verdict == "Escalate immediately to engineering lead."
    assert bundle is None
