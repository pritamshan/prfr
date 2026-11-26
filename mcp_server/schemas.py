"""The single source of truth for tool schemas (name, description, input
schema) in MCP form, plus their conversion to Anthropic's tool format."""

import mcp.types as types


TOOL_SPECS: list[types.Tool] = [
    types.Tool(
        name="list_assigned_customers",
        description=(
            "List customer accounts owned by the authenticated sales user, or list accounts for a specific "
            "account owner when used by an admin. Use this when the user asks which customers they handle, "
            "which accounts they own, or for their assigned account list."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_owner_email": {
                    "type": "string",
                    "description": (
                        "Optional account-owner email filter for admins, e.g. 'kate@prfr.example'. "
                        "Sales users do not need to provide this."
                    ),
                }
            },
        },
    ),
    types.Tool(
        name="search_customers",
        description=(
            "Search for clients by partial or approximate name. "
            "Use this when you are unsure of the exact stored name, the word order may be different, "
            "or the user gives only part of the name — e.g. 'Fable & Fern' vs 'Fern & Fable Mercantile'. "
            "Returns up to 5 matches with customer_id and name only. "
            "Call this before get_customer_profile whenever the name might not be exact, then pass the exact stored "
            "customer name into the follow-up tool."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Partial or approximate client name, e.g. 'lantern', 'Fable & Fern', or 'copperline emp'",
                }
            },
            "required": ["query"],
        },
    ),
    types.Tool(
        name="get_customer_profile",
        description=(
            "Look up a client's full profile by name. Returns customer ID, tier, industry, "
            "account owner, contract status, region, and renewal date. "
            "This is for sales/admin customer-account questions."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_name": {
                    "type": "string",
                    "description": "The client's name, e.g. 'Lanternfield Outfitters'. Prefer the exact stored name returned by search_customers when the user gave an approximate name.",
                }
            },
            "required": ["customer_name"],
        },
    ),
    types.Tool(
        name="get_customer_issue_context",
        description=(
            "Look up minimal customer routing context by name. Returns only customer_id, "
            "customer name, and account owner. Use this for support workflows that need "
            "issue-related customer context without exposing the full customer profile."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_name": {
                    "type": "string",
                    "description": "The client's name, e.g. 'Lanternfield Outfitters'. Prefer the exact stored name returned by search_customers when the user gave an approximate name.",
                }
            },
            "required": ["customer_name"],
        },
    ),
    types.Tool(
        name="get_open_issues",
        description=(
            "Retrieve all open issues for a client given their customer_id. "
            "Returns issue ID, title, status, severity, priority, owner team, "
            "assigned person, minimal customer routing context, and SLA due timestamp."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {
                    "type": "string",
                    "description": "UUID of the customer, obtained from get_customer_profile",
                }
            },
            "required": ["customer_id"],
        },
    ),
    types.Tool(
        name="get_all_open_issues",
        description=(
            "Retrieve all open issues across all customer accounts. "
            "Admin only. Use this for broad asks like 'what are all open issues?' or "
            "'show me all critical open issues' when the user is not asking about one specific customer."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
        },
    ),
    types.Tool(
        name="get_issue_history",
        description=(
            "Retrieve the full update history for a specific issue. "
            "Returns chronological list of updates with author, role, type, and content."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "issue_id": {
                    "type": "string",
                    "description": "UUID of the issue, obtained from get_open_issues",
                }
            },
            "required": ["issue_id"],
        },
    ),
    types.Tool(
        name="recommend_next_action",
        description=(
            "Recommend the next operational recovery action for a prfr wholesale apparel issue, "
            "using the issue summary, risk level, and live issue context. Best for asks like "
            "'what should we do next?' across quality defects, shipment delays, ASN / manifest problems, "
            "order-accuracy issues, RFID / barcode failures, and labeling or compliance problems. "
            "Does not write to the database. Safe for all roles."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "issue_id": {"type": "string"},
                "issue_summary": {"type": "string", "description": "Brief summary of the issue status"},
                "risk_level": {
                    "type": "string",
                    "enum": ["Low", "Medium", "High", "Critical"],
                },
                "missing_information": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of missing info that would improve the recommendation",
                },
            },
            "required": ["issue_id", "issue_summary", "risk_level"],
        },
    ),
    types.Tool(
        name="update_issue_status",
        description=(
            "Update the status of an issue and add an update note. "
            "Issue statuses are intentionally simple: only 'Open' or 'Closed'. "
            "Requires support_user or admin role."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "issue_id": {"type": "string"},
                "new_status": {
                    "type": "string",
                    "enum": ["Open", "Closed"],
                },
                "update_note": {"type": "string", "description": "Brief explanation of the status change"},
            },
            "required": ["issue_id", "new_status", "update_note"],
        },
    ),
    types.Tool(
        name="create_next_action",
        description=(
            "Create a next action record for an issue and assign it. "
            "Requires admin role."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "issue_id": {"type": "string"},
                "action_text": {"type": "string", "description": "What needs to be done"},
                "rationale": {"type": "string", "description": "Why this action is needed"},
                "assigned_to": {"type": "string", "description": "Email or name of the assignee"},
                "due_at": {"type": "string", "description": "ISO 8601 datetime, e.g. '2026-06-14T12:00:00Z'"},
            },
            "required": ["issue_id", "action_text", "rationale", "assigned_to"],
        },
    ),
    types.Tool(
        name="update_customer_profile",
        description=(
            "Update limited customer profile fields such as account owner, contract status, "
            "renewal date, and region. Requires admin role."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {"type": "string"},
                "account_owner": {"type": "string"},
                "account_owner_email": {"type": "string"},
                "contract_status": {"type": "string"},
                "renewal_date": {"type": "string", "description": "ISO date, e.g. '2026-12-31'"},
                "region": {"type": "string"},
            },
            "required": ["customer_id"],
        },
    ),
]


def export_tool_specs(tools: list[types.Tool] = TOOL_SPECS) -> list[dict]:
    """Turn MCP `types.Tool` objects into Anthropic Messages API tool dicts.

    Args:
        tools: Tools to convert; all of `TOOL_SPECS` by default.

    Returns:
        Dicts with `name`, `description` and `input_schema`, ready for the
        `tools` parameter of the Anthropic client.
    """
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "input_schema": spec.inputSchema,
        }
        for spec in tools
    ]
