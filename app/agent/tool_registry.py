import asyncpg
import functools
from mcp_server.schemas import export_tool_specs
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
from app.agent.model_manager import EngineGateway
from app.skills.recommend_next_action_skill import NextStepAdvisor


class ToolCatalog:
    """Holds the tool schemas and routes tool calls to their handlers, in-process.

    Stands in for a real MCP transport inside the app: it owns the shared
    `db_pool`, attaches `NextStepAdvisor` to `advise_next_step`,
    and dispatches `call_tool()` by tool name.
    """

    def __init__(self, db_pool: asyncpg.Pool, model_manager: EngineGateway):
        """Set up the name → handler table.

        Args:
            db_pool: asyncpg pool given to every handler.
            model_manager: Shared model wrapper, used to build the
                `NextStepAdvisor` for `advise_next_step`.
        """
        self._pool_handle = db_pool
        _advisor = NextStepAdvisor(model_manager)
        self._workers = {
            "list_assigned_customers": my_clients,
            "search_customers": find_clients,
            "get_customer_profile": client_dossier,
            "get_customer_issue_context": client_routing_card,
            "get_open_issues": open_tickets_for_client,
            "get_all_open_issues": list_every_open_ticket,
            "get_issue_history": ticket_timeline,
            # partial() binds the skill while keeping the handler's signature unchanged for callers.
            "recommend_next_action": functools.partial(advise_next_step, skill=_advisor),
            "create_next_action": record_next_step,
            "update_issue_status": set_ticket_state,
            "update_customer_profile": edit_client_profile,
        }

    def tool_specs(self) -> list[dict]:
        """Return every tool schema in Anthropic `tools` format."""
        return export_tool_specs()

    async def call_tool(self, name: str, arguments: dict, **extra_kwargs) -> dict:
        """Run the handler registered under `name`.

        Args:
            name: Tool name the model asked for.
            arguments: Tool arguments from the model.
            **extra_kwargs: Caller context (e.g. `user_role`, `user_email`,
                `author`) passed through to the handler.

        Returns:
            The handler's result dict, or `{"error": ...}` for an unknown
            tool name or an exception inside the handler.
        """
        worker = self._workers.get(name)
        if worker is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            return await worker(db_pool=self._pool_handle, **arguments, **extra_kwargs)
        except Exception as err:
            return {"error": str(err), "tool": name}
