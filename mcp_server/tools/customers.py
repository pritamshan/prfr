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
