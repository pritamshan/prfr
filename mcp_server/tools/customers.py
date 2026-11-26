"""Customer tool handlers: fuzzy search, assigned-account list, full profile,
minimal issue-routing context, and the admin profile update."""

import asyncpg


def _scrub_client_row(db_row: asyncpg.Record | dict | None) -> dict | None:
    """Copy a customer row into a dict without the internal `account_owner_email`.

    Args:
        db_row: Customer row, or None.

    Returns:
        The cleaned dict, or None when `row` is None.
    """
    if db_row is None:
        return None
    info = dict(db_row)
    info.pop("account_owner_email", None)
    return info


def _fuzzy_globs(ask_text: str) -> list[str]:
    """ILIKE patterns for a fuzzy name search.

    One pattern for the whole (whitespace-normalised) query, then one per
    word, where `&` and `-` also count as separators. So "Fable & Fern" can
    still hit a stored name with the words in another order.

    Args:
        ask_text: The text the user searched for.

    Returns:
        De-duplicated `%...%` patterns, or [] for a blank query.
    """
    normalised = " ".join(ask_text.split()).strip()
    if not normalised:
        return []

    word_parts = [
        jwt_token
        for jwt_token in normalised.replace("&", " ").replace("-", " ").split()
        if jwt_token
    ]
    globs: list[str] = []
    visited: set[str] = set()

    for unparsed in [normalised, *word_parts]:
        glob = f"%{unparsed}%"
        if glob not in visited:
            visited.add(glob)
            globs.append(glob)
    return globs


def _word_globs(ask_text: str) -> list[str]:
    """One ILIKE pattern per word, used to require that a name contains every
    word (in any order)."""
    return [f"%{jwt_token}%" for jwt_token in ask_text.replace("&", " ").replace("-", " ").split() if jwt_token]


async def _query_client_rows(
    link: asyncpg.Connection,
    *,
    select_list: str,
    ask_text: str,
    steward_email: str | None = None,
    cap: int = 5,
) -> list[asyncpg.Record]:
    """The fuzzy customer-name query shared by all customer read handlers.

    A row matches when its name equals the query (ignoring case), or matches
    any whole-query/word pattern, or contains every word. Exact matches sort
    first, then by name. `owner_email` limits results to that account owner
    (how sales users are restricted to their own customers).

    Args:
        link: An acquired asyncpg connection.
        select_list: SELECT column list, chosen by the caller.
        ask_text: Full or partial customer name.
        steward_email: Only return this owner's customers, when set.
        cap: Maximum rows.

    Returns:
        Matching customer rows.
    """
    globs = _fuzzy_globs(ask_text)
    token_globs = _word_globs(ask_text)
    if not globs:
        return []

    root_sql = f"""
        SELECT {select_list}
        FROM customers
        WHERE (
            LOWER(name) = LOWER($1)
            OR name ILIKE ANY($2::text[])
            OR (
                array_length($3::text[], 1) IS NOT NULL
                AND name ILIKE ALL($3::text[])
            )
        )
    """
    if steward_email:
        return await link.fetch(
            root_sql + """
              AND account_owner_email = $4
            ORDER BY
              CASE WHEN LOWER(name) = LOWER($1) THEN 0 ELSE 1 END,
              name
            LIMIT $5
            """,
            ask_text,
            globs,
            token_globs,
            steward_email,
            cap,
        )

    return await link.fetch(
        root_sql + """
        ORDER BY
          CASE WHEN LOWER(name) = LOWER($1) THEN 0 ELSE 1 END,
          name
        LIMIT $4
        """,
        ask_text,
        globs,
        token_globs,
        cap,
    )


async def find_clients(
    query: str,
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Find customers by partial or approximate name.

    Sales users only see customers they own; other roles search everyone.
    Only `customer_id` and `name` come back, so the model can follow up with
    the exact stored name.

    Args:
        query: Partial or approximate customer name.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role (drives the ownership filter).
        user_email: Caller's email; required for `sales_user`.

    Returns:
        `matches` (list of `{customer_id, name}`) with an optional `message`,
        or an `error` when sales user context is missing.
    """
    globs = _fuzzy_globs(query)
    if not globs:
        return {"matches": [], "message": "Please provide part of the customer name to search."}

    async with db_pool.acquire() as link:
        if user_role == "sales_user":
            if not user_email:
                return {"error": "Missing authenticated user context for sales ownership checks."}
            db_rows = await _query_client_rows(
                link,
                select_list="id::text AS customer_id, name",
                ask_text=query,
                steward_email=user_email,
            )
        else:
            db_rows = await _query_client_rows(
                link,
                select_list="id::text AS customer_id, name",
                ask_text=query,
            )
    if not db_rows:
        return {"matches": [], "message": f"No clients found matching '{query}'"}
    return {"matches": [dict(rec) for rec in db_rows]}


async def my_clients(
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
    account_owner_email: str | None = None,
) -> dict:
    """List the accounts a sales user owns, or an admin-chosen owner's accounts.

    Support users are refused. Sales users always get their own accounts.
    Admins may filter by `account_owner_email`; without it they get every
    customer (first 20 by name).

    Args:
        db_pool: Shared asyncpg pool.
        user_role: Caller's role.
        user_email: Caller's email (the owner filter for `sales_user`).
        account_owner_email: Optional owner filter for admins.

    Returns:
        `customers`, `count` and `account_owner_email` ("all" when not
        filtered), or an `error`.
    """
    if user_role == "support_user":
        return {
            "error": (
                "Support users cannot access customer account lists. "
                "They can only access issue data plus minimal customer routing context."
            )
        }

    if user_role == "sales_user":
        if not user_email:
            return {"error": "Missing authenticated user context for sales ownership checks."}
        steward_email = user_email
    else:
        steward_email = account_owner_email

    async with db_pool.acquire() as link:
        if steward_email:
            db_rows = await link.fetch(
                """
                SELECT id::text AS customer_id, name, tier, region, contract_status
                FROM customers
                WHERE account_owner_email = $1
                ORDER BY name
                """,
                steward_email,
            )
        else:
            db_rows = await link.fetch(
                """
                SELECT id::text AS customer_id, name, tier, region, contract_status
                FROM customers
                ORDER BY name
                LIMIT 20
                """
            )

    return {
        "customers": [dict(db_row) for db_row in db_rows],
        "count": len(db_rows),
        "account_owner_email": steward_email or "all",
    }


async def client_dossier(
    customer_name: str,
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Return a customer's full profile, looked up by (near-)exact name.

    Sales users additionally get an access-denied error for customers they
    do not own.

    Args:
        customer_name: Customer name, ideally the exact stored one.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role.
        user_email: Caller's email (ownership check for `sales_user`).

    Returns:
        The profile without `account_owner_email`, or an `error` when there
        is no match, more than one match, or no access.
    """
    async with db_pool.acquire() as link:
        db_rows = await _query_client_rows(
            link,
            select_list="""
                id::text AS customer_id, name, tier, industry,
                account_owner, account_owner_email, contract_status, region,
                renewal_date::text AS renewal_date
            """,
            ask_text=customer_name,
            steward_email=user_email if user_role == "sales_user" else None,
            cap=2,
        )
    if not db_rows:
        return {"error": f"No client named '{customer_name}' found. Use search_customers to find the exact name."}
    if len(db_rows) > 1:
        return {
            "error": (
                f"Multiple customers matched '{customer_name}'. "
                "Use search_customers first and then pass the exact stored customer name."
            )
        }
    db_row = db_rows[0]
    if user_role == "sales_user" and db_row["account_owner_email"] != user_email:
        return {
            "error": (
                f"You do not have access to customer '{customer_name}'. "
                "Sales users can only access customers assigned to them."
            )
        }
    return _scrub_client_row(db_row)


async def client_routing_card(
    customer_name: str,
    db_pool: asyncpg.Pool,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Return only id, name and account owner for a customer, by name.

    Lets support resolve a customer for issue work without seeing the full
    profile. Sales users get the same ownership check as the profile tool.

    Args:
        customer_name: Customer name, ideally the exact stored one.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role.
        user_email: Caller's email (ownership check for `sales_user`).

    Returns:
        `customer_id`, `name` and `account_owner`, or an `error` when there
        is no match, more than one match, or no access.
    """
    async with db_pool.acquire() as link:
        db_rows = await _query_client_rows(
            link,
            select_list="id::text AS customer_id, name, account_owner, account_owner_email",
            ask_text=customer_name,
            steward_email=user_email if user_role == "sales_user" else None,
            cap=2,
        )
    if not db_rows:
        return {"error": f"No client named '{customer_name}' found. Use search_customers to find the exact name."}
    if len(db_rows) > 1:
        return {
            "error": (
                f"Multiple customers matched '{customer_name}'. "
                "Use search_customers first and then pass the exact stored customer name."
            )
        }
    db_row = db_rows[0]
    if user_role == "sales_user" and db_row["account_owner_email"] != user_email:
        return {
            "error": (
                f"You do not have access to customer '{customer_name}'. "
                "Sales users can only access customers assigned to them."
            )
        }
    return _scrub_client_row(db_row)


async def edit_client_profile(
    customer_id: str,
    account_owner: str | None = None,
    account_owner_email: str | None = None,
    contract_status: str | None = None,
    renewal_date: str | None = None,
    region: str | None = None,
    db_pool: asyncpg.Pool | None = None,
    user_role: str | None = None,
    user_email: str | None = None,
) -> dict:
    """Change one or more customer fields (admins only, enforced by RBAC upstream).

    Only fields that were actually passed are written, so a partial update
    never overwrites other columns with NULL.

    Args:
        customer_id: UUID of the customer.
        account_owner: New owner name.
        account_owner_email: New owner email.
        contract_status: New contract status.
        renewal_date: New renewal date (ISO date text).
        region: New region.
        db_pool: Shared asyncpg pool.
        user_role: Caller's role (not used here; RBAC already ran).
        user_email: Caller's email (not used here; same reason).

    Returns:
        The updated customer without `account_owner_email`, plus `updated`
        and `confirmation`; or an `error` when no field was given or the
        customer does not exist.
    """
    # Build SET entries only for the fields provided. Each placeholder number
    # is taken from the current length of `values`, so they always line up.
    changes: list[str] = []
    sql_args: list = []

    if account_owner is not None:
        changes.append(f"account_owner = ${len(sql_args) + 1}")
        sql_args.append(account_owner)
    if account_owner_email is not None:
        changes.append(f"account_owner_email = ${len(sql_args) + 1}")
        sql_args.append(account_owner_email)
    if contract_status is not None:
        changes.append(f"contract_status = ${len(sql_args) + 1}")
        sql_args.append(contract_status)
    if renewal_date is not None:
        changes.append(f"renewal_date = ${len(sql_args) + 1}::date")
        sql_args.append(renewal_date)
    if region is not None:
        changes.append(f"region = ${len(sql_args) + 1}")
        sql_args.append(region)

    if not changes:
        return {"error": "No customer fields were provided to update."}

    sql_args.append(customer_id)
    async with db_pool.acquire() as link:
        db_row = await link.fetchrow(
            f"""
            UPDATE customers
            SET {", ".join(changes)}, updated_at = now()
            WHERE id = ${len(sql_args)}::uuid
            RETURNING id::text AS customer_id, name, account_owner, account_owner_email, contract_status,
                      region, renewal_date::text AS renewal_date
            """,
            *sql_args,
        )

    if db_row is None:
        return {"error": f"No customer found for id '{customer_id}'."}

    outcome = _scrub_client_row(db_row)
    outcome["updated"] = True
    outcome["confirmation"] = f"Updated customer profile for {outcome['name']}."
    return outcome
