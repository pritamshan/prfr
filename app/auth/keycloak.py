"""Checks Keycloak-issued bearer tokens and turns them into a `CallerIdentity`."""

from dataclasses import dataclass
import httpx
from jose import jwt, JWTError
from fastapi import HTTPException, Security
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.config import config_values

_signing_keys_cache: dict | None = None
_bearer_scheme = HTTPBearer()


@dataclass
class CallerIdentity:
    """Who is calling, taken from a verified JWT.

    Attributes:
        id: The token's subject (`sub`).
        email: The token's `email` claim, or "" when missing.
        role: The first known role in `realm_access.roles`
            (`sales_user`, `support_user` or `admin`).
    """

    id: str
    email: str
    role: str


async def _fetch_signing_keys() -> dict:
    """Download the realm's public signing keys (JWKS) once and reuse them.

    The keys stay in the module-level `_signing_keys_cache` for the life of the
    process and are not refreshed if Keycloak rotates them.

    Returns:
        Keycloak's JWKS document.
    """
    global _signing_keys_cache
    if _signing_keys_cache is None:
        address = f"{config_values.keycloak_url}/realms/{config_values.keycloak_realm}/protocol/openid-connect/certs"
        async with httpx.AsyncClient() as http_client:
            raw_reply = await http_client.get(address, timeout=10)
            raw_reply.raise_for_status()
            _signing_keys_cache = raw_reply.json()
    return _signing_keys_cache


async def resolve_caller(
    credentials: HTTPAuthorizationCredentials = Security(_bearer_scheme),
) -> CallerIdentity:
    """FastAPI dependency: verify the bearer token and return the caller.

    The signature is checked (RS256) against the cached JWKS. Audience is
    deliberately not checked (`verify_aud=False`). Realm roles are filtered to
    the three roles prfr knows, and the first one is used.

    Args:
        credentials: Bearer token pulled from the request by `HTTPBearer`.

    Returns:
        The caller's `CallerIdentity`.

    Raises:
        HTTPException: 401 for an invalid token, 403 when it has no known role.
    """
    jwt_token = credentials.credentials
    try:
        signing_keys = await _fetch_signing_keys()
        bundle = jwt.decode(
            jwt_token,
            signing_keys,
            algorithms=["RS256"],
            options={"verify_aud": False},
        )
    except JWTError as err:
        raise HTTPException(status_code=401, detail=f"Invalid token: {err}")

    recognised_duties = {"sales_user", "support_user", "admin"}
    granted_duties = bundle.get("realm_access", {}).get("roles", [])
    caller_duties = [rec for rec in granted_duties if rec in recognised_duties]

    if not caller_duties:
        raise HTTPException(status_code=403, detail="No valid role found in token")

    return CallerIdentity(
        id=bundle["sub"],
        email=bundle.get("email", ""),
        role=caller_duties[0],
    )
