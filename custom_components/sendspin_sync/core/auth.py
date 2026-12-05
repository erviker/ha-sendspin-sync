"""Music Assistant browser login: build the login URL and turn the returned code
into a long-lived token.

Verified against Music Assistant 2.10.15 (``controllers/webserver``):

- ``GET /login?return_url=…&device_name=…`` serves the login page. Both the
  built-in username/password login (``POST /auth/login``) and OAuth providers
  such as Home Assistant (``/auth/authorize`` → ``/auth/callback``) end with a
  browser redirect to ``return_url`` with ``code=<token>`` appended
  (``build_code_redirect_url``).
- That code is a regular *short-lived* session token (JWT, claim
  ``is_long_lived`` false, sliding 30 day expiry).
- ``return_url`` validation (``helpers/redirect_validation.py``): same origin as
  MA, localhost, private IPs, MA's own base/external URL and
  ``http(s)://homeassistant.local/`` (no port) are *trusted*. Anything else is
  *external*: the password login rejects it (HTTP 400 "Invalid return_url",
  which MA's login page shows as "Network error"), OAuth providers show a
  consent page first and then redirect (``oauth_callback.html``).
- ``auth/token/create`` (any authenticated user) creates a long-lived token
  (1 year, no renewal); ``auth/token/revoke`` deletes a token by id (the JWT
  ``jti``); ``auth/tokens`` lists the user's tokens.
"""

from __future__ import annotations

import base64
import ipaddress
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlparse

import aiohttp

from .ma_client import MaAuthError, MaClient, MaConnectionError, MaError

TOKEN_NAME = "Home Assistant - Sendspin Sync"
LOGIN_DEVICE_NAME = "Home Assistant - Sendspin Sync (login)"
CALLBACK_PATH = "/api/sendspin_sync/auth/callback"


class NotAdminError(MaError):
    """The MA user cannot change player settings."""


def jwt_claims(token: str) -> dict[str, Any]:
    """Read (not verify) the claims of an MA JWT. MA verifies it on every call."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


def callback_url(ha_base_url: str, state: str) -> str:
    return f"{ha_base_url.rstrip('/')}{CALLBACK_PATH}?state={quote(state, safe='')}"


def login_url(ma_browser_url: str, return_url: str) -> str:
    return (
        f"{ma_browser_url.rstrip('/')}/login?return_url={quote(return_url, safe='')}"
        f"&device_name={quote(LOGIN_DEVICE_NAME, safe='')}"
    )


def redirect_category(return_url: str, ma_base_url: str | None, ma_external_url: str | None) -> str:
    """Mirror of MA's classification for the return URL (without the request origin).

    "trusted": every login method works. "external": only OAuth providers (with
    a consent page); the username/password login refuses it.
    """
    parsed = urlparse(return_url)
    host = parsed.hostname or ""
    if return_url.startswith(("http://homeassistant.local/", "https://homeassistant.local/")):
        return "trusted"
    if host in ("localhost", "127.0.0.1", "::1"):
        return "trusted"
    try:
        if ipaddress.ip_address(host).is_private:
            return "trusted"
    except ValueError:
        pass
    if ma_base_url and urlparse(ma_base_url).netloc == parsed.netloc:
        return "trusted"
    if ma_external_url:
        ext = urlparse(ma_external_url)
        if (ext.scheme, ext.netloc) == (parsed.scheme, parsed.netloc):
            return "trusted"
    return "external"


async def server_info(session: aiohttp.ClientSession, api_url: str) -> dict[str, Any]:
    """Unauthenticated ``GET /info`` (version, base_url, external_url)."""
    try:
        async with session.get(
            f"{api_url.rstrip('/')}/info", timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            if resp.status != 200:
                raise MaConnectionError(f"/info: HTTP {resp.status}")
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise MaConnectionError(f"/info: {err!r}") from err


@dataclass
class ExchangeResult:
    token: str
    username: str | None
    warnings: list[str] = field(default_factory=list)


async def exchange_code(
    session: aiohttp.ClientSession, api_url: str, code: str, token_name: str = TOKEN_NAME
) -> ExchangeResult:
    """Turn the login code into a long-lived admin token and clean up.

    Revokes the short-lived login session and earlier tokens this integration
    created (same name), so tokens do not pile up on reauth.
    """
    warnings: list[str] = []
    claims = jwt_claims(code)
    login_client = MaClient(session, api_url, code)
    me = await login_client.command("auth/me")  # raises MaAuthError on a bad code
    try:
        # UserRole.ADMIN in music_assistant_models; custom roles are plain strings
        role = (me or {}).get("role") or claims.get("role")
        if role != "admin":
            raise NotAdminError(f"user role is {role!r}")
        if claims.get("is_long_lived"):
            token = code
        else:
            token = await login_client.command("auth/token/create", name=token_name)
            if not isinstance(token, str) or not token:
                raise MaError("auth/token/create returned no token")
    except MaError:
        # do not leave the login session behind when the setup fails
        if not claims.get("is_long_lived") and claims.get("jti"):
            try:
                await login_client.command("auth/token/revoke", token_id=claims["jti"])
            except MaError:
                pass
        raise

    client = MaClient(session, api_url, token)
    new_id = jwt_claims(token).get("jti")
    try:
        if not claims.get("is_long_lived") and claims.get("jti"):
            await client.command("auth/token/revoke", token_id=claims["jti"])
        for row in await client.command("auth/tokens") or []:
            if (
                row.get("name") == token_name
                and row.get("token_id")
                and row.get("token_id") != new_id
            ):
                await client.command("auth/token/revoke", token_id=row["token_id"])
    except MaError as err:
        warnings.append(f"cleanup: {err}")
    return ExchangeResult(token=token, username=(me or {}).get("username"), warnings=warnings)


__all__ = [
    "CALLBACK_PATH",
    "ExchangeResult",
    "MaAuthError",
    "NotAdminError",
    "TOKEN_NAME",
    "callback_url",
    "exchange_code",
    "jwt_claims",
    "login_url",
    "redirect_category",
    "server_info",
]
