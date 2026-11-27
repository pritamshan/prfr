"""Optional MCP server definition. The FastAPI app does not use it (it calls
tools in-process through ToolCatalog); it exists so the same tools could
be served over a real MCP transport such as SSE later."""

import json
from mcp.server import Server
import mcp.types as types
from mcp_server.schemas import TOOL_SPECS

# MCP server object holding the protocol-level tool definitions.
# In this version tools are called directly, not over a transport.
# To serve them over HTTP/SSE later, run this server with an SSE transport.
tool_server = Server("prfr-mcp")


@tool_server.list_tools()
async def advertise_operations() -> list[types.Tool]:
    """List every tool schema for a connected MCP client."""
    return TOOL_SPECS


@tool_server.call_tool()
async def dispatch_operation(name: str, arguments: dict) -> list[types.TextContent]:
    """Run one tool by name for an MCP client.

    Args:
        name: Tool name from `TOOL_SPECS`.
        arguments: Keyword arguments for the handler.

    Returns:
        One `TextContent` holding the handler's result as JSON, or an error
        payload when the tool name is unknown.
    """
    # Only reached when the server runs on a transport; the app itself goes
    # through ToolCatalog.
    from mcp_server.tools.customers import (
        my_clients,
        find_clients,
        client_dossier,
        client_routing_card,
        edit_client_profile,
    )
    from mcp_server.tools.issues import list_every_open_ticket, open_tickets_for_client, ticket_timeline
    from mcp_server.tools.next_actions import (
        advise_next_step,
        record_next_step,
        set_ticket_state,
    )

    workers = {
        "list_assigned_customers": list_assigned_customers,
        "search_customers": search_customers,
        "get_customer_profile": get_customer_profile,
        "get_customer_issue_context": get_customer_issue_context,
        "get_open_issues": get_open_issues,
        "get_all_open_issues": get_all_open_issues,
        "get_issue_history": get_issue_history,
        "recommend_next_action": recommend_next_action,
        "create_next_action": create_next_action,
        "update_issue_status": update_issue_status,
        "update_customer_profile": update_customer_profile,
    }
    handler_fn = workers.get(name)
    if handler_fn is None:
        return [types.TextContent(type="text", text=json.dumps({"error": f"Unknown tool: {name}"}))]
    outcome = await handler_fn(**arguments)
    return [types.TextContent(type="text", text=json.dumps(outcome))]
