"""Fixed table of which role may perform which action; used by the agent's RBAC check."""

_ROLE_GRANTS: dict[str, set[str]] = {
    "sales_user": {
        "list_assigned_customers",
        "search_customer",
        "read_customer_profile",
        "read_issues",
        "read_issue_history",
        "recommend_next_action",
    },
    "support_user": {
        "search_customer",
        "read_customer_context",
        "read_issues",
        "read_issue_history",
        "recommend_next_action",
        "update_issue",
    },
    "admin": {
        "list_assigned_customers",
        "search_customer",
        "read_customer_profile",
        "read_customer_context",
        "read_issues",
        "read_all_issues",
        "read_issue_history",
        "recommend_next_action",
        "update_issue",
        "create_next_action",
        "update_next_action",
        "update_customer",
    },
}


def is_permitted(role: str, action: str) -> bool:
    """Return True when `role` is allowed to perform `action`.

    Args:
        role: `sales_user`, `support_user`, `admin`, or anything else.
        action: RBAC action name (see `_OPERATION_PERMISSIONS` in the agent).

    Returns:
        True if permitted; False otherwise, including unknown roles/actions.
    """
    return action in _ROLE_GRANTS.get(role, set())
