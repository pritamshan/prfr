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


async def list_every_open_ticket(
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Every open issue across all customers (admins only).

    Args:
        db_pool: Shared asyncpg pool.
        user_role: Caller's role; must be `admin`.
        user_email: Not used; kept so all issue tools share one signature.

    Returns:
        `issues`, or an `error` for non-admins.
    """
    if user_role != "admin":
        return {"error": "Only admins can view all open issues across all customer accounts."}

    async with db_pool.acquire() as link:
        db_rows = await link.fetch(
            f"""
            SELECT issues.id::text AS issue_id, title, status, severity, priority,
                   owner_team, assigned_to,
                   customers.id::text AS customer_id,
                   customers.name AS customer_name,
                   customers.account_owner AS account_owner,
                   sla_due_at::text AS sla_due_at,
                   issues.updated_at::text AS updated_at
            FROM issues
            JOIN customers ON customers.id = issues.customer_id
            WHERE status != 'Closed'
            {_TICKET_SORT_SQL}
            """
        )
    return {"issues": [dict(rec) for rec in db_rows]}


async def ticket_timeline(
    issue_id: str,
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """An issue's updates, oldest first.

    Args:
        issue_id: UUID of the issue.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role.
        user_email: Caller's email; for `sales_user` it must own the issue's customer.

    Returns:
        `issue_id` and `updates`, or an `error` when the issue is unknown or
        not allowed.
    """
    async with db_pool.acquire() as link:
        stewardship = await link.fetchrow(
            """
            SELECT issues.customer_id::text AS customer_id, customers.account_owner_email
            FROM issues
            JOIN customers ON customers.id = issues.customer_id
            WHERE issues.id = $1::uuid
            """,
            issue_id,
        )
        if stewardship is None:
            return {"error": f"No issue found for id '{issue_id}'."}
        if user_role == "sales_user" and stewardship["account_owner_email"] != user_email:
            return {
                "error": (
                    "You do not have access to this issue's history. "
                    "Sales users can only access issues for customers assigned to them."
                )
            }
        db_rows = await link.fetch(
            """
            SELECT id::text AS update_id, author, author_role,
                   update_type, content,
                   created_at::text AS created_at
            FROM issue_updates
            WHERE issue_id = $1::uuid
            ORDER BY created_at ASC
            """,
            issue_id,
        )
    return {"issue_id": issue_id, "updates": [dict(rec) for rec in db_rows]}
