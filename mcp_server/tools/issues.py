"""Issue read tool handlers: open issues for one customer, open issues across
all customers, and an issue's update history."""

import asyncpg


# Ordering used by both issue lists: most severe first, then soonest SLA.
_TICKET_SORT_SQL = """
ORDER BY
  CASE severity
    WHEN 'Critical' THEN 1
    WHEN 'High' THEN 2
    WHEN 'Medium' THEN 3
    ELSE 4
  END,
  sla_due_at ASC NULLS LAST
"""


async def _client_visibility(
    link: asyncpg.Connection,
    client_ref: str,
    caller_duty: str | None,
    caller_email: str | None,
) -> tuple[bool, bool]:
    """Tell whether a customer exists and whether the caller may see it.

    Any non-sales role may see an existing customer; a sales user only one
    they own.

    Args:
        link: An acquired asyncpg connection.
        client_ref: UUID of the customer.
        caller_duty: Caller's role.
        caller_email: Caller's email (ownership check for `sales_user`).

    Returns:
        `(exists, allowed)`.
    """
    db_row = await link.fetchrow(
        """
        SELECT account_owner_email
        FROM customers
        WHERE id = $1::uuid
        """,
        client_ref,
    )
    if db_row is None:
        return False, False
    if caller_duty != "sales_user":
        return True, True
    return True, db_row["account_owner_email"] == caller_email


async def open_tickets_for_client(
    customer_id: str,
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """A customer's issues that are not Closed, most severe / soonest due first.

    Args:
        customer_id: UUID of the customer.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role.
        user_email: Caller's email (ownership check for `sales_user`).

    Returns:
        `issues`, or an `error` when the customer is unknown or not allowed.
    """
    async with db_pool.acquire() as link:
        present, permitted = await _client_visibility(link, customer_id, user_role, user_email)
        if not present:
            return {"error": f"No customer found for id '{customer_id}'."}
        if user_role == "sales_user" and not permitted:
            return {
                "error": (
                    "You do not have access to this customer's issues. "
                    "Sales users can only access customers assigned to them."
                )
            }
        db_rows = await link.fetch(
            f"""
            SELECT issues.id::text AS issue_id, title, status, severity, priority,
                   owner_team, assigned_to,
                   customers.name AS customer_name,
                   customers.account_owner AS account_owner,
                   sla_due_at::text AS sla_due_at,
                   issues.updated_at::text AS updated_at
            FROM issues
            JOIN customers ON customers.id = issues.customer_id
            WHERE customer_id = $1::uuid
              AND status != 'Closed'
            {_TICKET_SORT_SQL}
            """,
            customer_id,
        )
    return {"issues": [dict(rec) for rec in db_rows]}
