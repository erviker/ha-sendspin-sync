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
  ``jti``), a user may revoke any of their own tokens (with the token itself
  too); ``auth/tokens`` lists the user's tokens.
- ``config/players/save`` (the sync delay) needs the ``config.players.write``
  scope: role ``admin`` (all scopes) and the internal ``service`` role have it,
  ``user`` and ``guest`` do not.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlparse

import aiohttp

from .ma_client import (
    MaAuthError,
    MaClient,
    MaConnectionError,
    MaError,
    MaRedirectError,
    describe_error,
    redirect_origin,
)

# 0.3.2 and older named every token this; it is only revoked when it is the
# token of the entry being replaced (another Home Assistant may use the name)
TOKEN_NAME = "Home Assistant - Sendspin Sync"
LOGIN_DEVICE_NAME = "Home Assistant - Sendspin Sync (login)"
CALLBACK_PATH = "/api/sendspin_sync/auth/callback"
# roles that may save player settings (config.players.write) in MA 2.10
WRITE_ROLES = ("admin", "service")


def token_name(instance_id: str) -> str:
    """Per Home Assistant instance token name, so cleanup never touches the
    tokens of another Home Assistant using the same MA user."""
    return f"{TOKEN_NAME} ({instance_id[:8]})" if instance_id else TOKEN_NAME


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


# Supervisor add-on hostnames on the internal hassio network, e.g.
# d5369777-music-assistant (repository hash or "local", then the add-on slug)
_ADDON_HOST = re.compile(r"^(?:[0-9a-f]{8}|local)-[a-z0-9-]+$")
_HASSIO_NETWORK = ipaddress.ip_network("172.30.32.0/23")


def insecure_url(url: str) -> bool:
    """The token would cross a network in clear text: plain http to a host
    that is neither loopback nor the Music Assistant add-on on the internal
    Supervisor network."""
    parsed = urlparse(url)
    if parsed.scheme != "http":
        return False
    host = (parsed.hostname or "").lower()
    if host == "localhost" or _ADDON_HOST.match(host):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (ip.is_loopback or ip in _HASSIO_NETWORK)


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
            f"{api_url.rstrip('/')}/info",
            timeout=aiohttp.ClientTimeout(total=10),
            allow_redirects=False,
        ) as resp:
            if 300 <= resp.status < 400:
                raise MaRedirectError("/info", resp.status, redirect_origin(resp))
            if resp.status != 200:
                raise MaConnectionError(f"/info: HTTP {resp.status}")
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise MaConnectionError(f"/info: {describe_error(err)}") from None


@dataclass
class ExchangeResult:
    token: str
    username: str | None
    warnings: list[str] = field(default_factory=list)
    # True when this integration created the token (and may revoke it later)
    created: bool = False


async def exchange_code(
    session: aiohttp.ClientSession,
    api_url: str,
    code: str,
    name: str = TOKEN_NAME,
    previous_token_id: str | None = None,
) -> ExchangeResult:
    """Turn the login code into a long-lived admin token and clean up.

    Revokes the short-lived login session, earlier tokens of this Home
    Assistant (``name``) and, for the legacy shared name, only the token of the
    entry being replaced (``previous_token_id``), so tokens do not pile up on
    reauth without touching other installations.
    """
    warnings: list[str] = []
    claims = jwt_claims(code)
    login_client = MaClient(session, api_url, code)
    me = await login_client.command("auth/me")  # raises MaAuthError on a bad code
    try:
        # UserRole.ADMIN in music_assistant_models; custom roles are plain strings
        role = (me or {}).get("role") or claims.get("role")
        if role not in WRITE_ROLES:
            raise NotAdminError(f"user role is {role!r}")
        created = not claims.get("is_long_lived")
        if not created:
            token = code
        else:
            token = await login_client.command("auth/token/create", name=name)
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
            token_id = row.get("token_id")
            if not token_id or token_id == new_id:
                continue
            own_name = row.get("name") == name
            replaced = row.get("name") == TOKEN_NAME and token_id == previous_token_id
            if own_name or replaced:
                await client.command("auth/token/revoke", token_id=token_id)
    except MaError as err:
        warnings.append(f"cleanup: {err}")
    return ExchangeResult(
        token=token, username=(me or {}).get("username"), warnings=warnings, created=created
    )


async def revoke_own_token(
    session: aiohttp.ClientSession,
    api_url: str,
    token: str,
    created: bool | None,
    names: tuple[str, ...] = (TOKEN_NAME,),
) -> bool:
    """Best effort: revoke a token this integration created, using the token.

    ``created`` is the flag stored with the entry; ``None`` (entries from 0.3.2
    and older) falls back to the token's name: it is only revoked when MA lists
    it under one of ``names``. Returns True when MA revoked it.
    """
    token_id = jwt_claims(token).get("jti")
    if not token_id or created is False:
        return False
    client = MaClient(session, api_url, token, timeout=10)
    try:
        if created is None:
            rows = await client.command("auth/tokens") or []
            if not any(r.get("token_id") == token_id and r.get("name") in names for r in rows):
                return False
        await client.command("auth/token/revoke", token_id=token_id)
    except MaError:
        return False
    return True


async def revoke_login_code(session: aiohttp.ClientSession, api_url: str, code: str) -> bool:
    """Best effort: end a short-lived MA login session with its own code.

    Used when a login code arrives for a request we no longer know, so the
    session MA created for it does not stay valid. Long-lived tokens are
    never touched.
    """
    claims = jwt_claims(code)
    if not claims.get("jti") or claims.get("is_long_lived") is not False:
        return False
    try:
        await MaClient(session, api_url, code, timeout=10).command(
            "auth/token/revoke", token_id=claims["jti"]
        )
    except MaError:
        return False
    return True


__all__ = [
    "CALLBACK_PATH",
    "ExchangeResult",
    "MaAuthError",
    "NotAdminError",
    "TOKEN_NAME",
    "WRITE_ROLES",
    "callback_url",
    "exchange_code",
    "insecure_url",
    "jwt_claims",
    "login_url",
    "redirect_category",
    "revoke_login_code",
    "revoke_own_token",
    "server_info",
    "token_name",
]
