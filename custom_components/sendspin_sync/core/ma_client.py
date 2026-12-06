"""Minimal async client for the Music Assistant HTTP JSON-RPC API.

MA (2.10.x) accepts ``POST /api`` with ``{"command", "args", "message_id"}``
and a ``Authorization: Bearer <token>`` header. A successful call returns
the bare JSON result; errors come back as plain text with a 4xx/5xx status.
"""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

import aiohttp
from yarl import URL

DELAY_KEY = "sendspin_static_delay"
DELAY_MIN_MS = 0
DELAY_MAX_MS = 5000


class MaError(Exception):
    """Base error for Music Assistant calls."""


class MaAuthError(MaError):
    """MA rejected the token (401/403)."""


class MaConnectionError(MaError):
    """MA could not be reached."""


class MaCommandError(MaError):
    """MA returned an error for the command."""

    def __init__(self, command: str, status: int, text: str) -> None:
        super().__init__(f"{command}: HTTP {status}: {text[:200]}")
        self.command = command
        self.status = status


class MaRedirectError(MaCommandError):
    """MA (or a proxy in front of it) answered with a redirect. Never followed:
    the bearer token would go along."""

    def __init__(self, command: str, status: int, location: str) -> None:
        super().__init__(command, status, f"redirect to {location or '?'} (use that address)")
        self.location = location


def redirect_origin(resp: aiohttp.ClientResponse) -> str:
    """Scheme, host and port of a redirect target (no path, no credentials)."""
    target = resp.headers.get("Location")
    if not target:
        return ""
    try:
        return str(resp.url.join(URL(target)).origin())
    except ValueError:
        return ""


class QueueTooLargeError(MaError):
    """The queue has more items than we are willing to read."""


QUEUE_PAGE = 500


def describe_error(err: BaseException) -> str:
    """Safe text for a transport error: the exception type only.

    Never ``repr(err)`` or ``str(err)`` of aiohttp errors: a
    ``ClientResponseError`` (e.g. ``TooManyRedirects``) carries the request
    info, including the ``Authorization`` header, in its repr.
    """
    return type(err).__name__


def clamp_delay(value: float) -> int:
    """Round and clamp a delay to the range MA accepts."""
    return max(DELAY_MIN_MS, min(DELAY_MAX_MS, int(round(value))))


class MaClient:
    """Thin wrapper around MA's ``/api`` endpoint."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        token: str,
        timeout: float = 15.0,
    ) -> None:
        self._session = session
        self._url = url.rstrip("/") + "/api"
        self._token = token
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._ids = itertools.count(1)

    def __repr__(self) -> str:  # never leak the token
        return f"MaClient(url={self._url!r})"

    async def command(self, command: str, **args: Any) -> Any:
        payload = {"command": command, "args": args, "message_id": f"sss-{next(self._ids)}"}
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            # never follow redirects: aiohttp would resend the bearer token to
            # the new location, and its redirect errors carry the header
            async with self._session.post(
                self._url,
                json=payload,
                headers=headers,
                timeout=self._timeout,
                allow_redirects=False,
            ) as resp:
                if 300 <= resp.status < 400:
                    raise MaRedirectError(command, resp.status, redirect_origin(resp))
                text = await resp.text()
                if resp.status in (401, 403):
                    raise MaAuthError(f"{command}: HTTP {resp.status}")
                if resp.status >= 400:
                    raise MaCommandError(command, resp.status, self._redact(text))
                if not text:
                    return None
                try:
                    return await resp.json(content_type=None)
                except ValueError:
                    raise MaCommandError(command, resp.status, "invalid JSON") from None
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            # from None: a logged traceback must not show the aiohttp error either
            raise MaConnectionError(f"{command}: {describe_error(err)}") from None

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    # players -----------------------------------------------------------------

    async def players(self) -> list[dict[str, Any]]:
        result = await self.command("players/all")
        return list(result or [])

    async def volume_set(self, player_id: str, volume_level: int) -> None:
        await self.command(
            "players/cmd/volume_set", player_id=player_id, volume_level=int(volume_level)
        )

    async def volume_mute(self, player_id: str, muted: bool) -> None:
        await self.command("players/cmd/volume_mute", player_id=player_id, muted=bool(muted))

    # config --------------------------------------------------------------------

    async def get_delay(self, target_id: str) -> tuple[bool, int | None]:
        """Return (supported, value) of the Sendspin static delay.

        The config entry only exists while the Sendspin client is connected
        and announces delay support, so a missing entry means unsupported or
        offline right now. ``get_entries`` returns entry *definitions* (their
        ``value`` is always empty), so the stored value is read separately.
        """
        entries = await self.command("config/players/get_entries", player_id=target_id)
        entry = next((e for e in entries or [] if e.get("key") == DELAY_KEY), None)
        if entry is None:
            return False, None
        value = await self.command("config/players/get_value", player_id=target_id, key=DELAY_KEY)
        if value is None:
            value = entry.get("default_value")
        return True, int(value) if value is not None else 0

    async def set_delay(self, target_id: str, delay_ms: float) -> int:
        value = clamp_delay(delay_ms)
        await self.command(
            "config/players/save", player_id=target_id, values={DELAY_KEY: value}
        )
        return value

    # queues --------------------------------------------------------------------

    async def queue_get(self, queue_id: str) -> dict[str, Any] | None:
        return await self.command("player_queues/get", queue_id=queue_id)

    async def queue_items(
        self, queue_id: str, limit: int = QUEUE_PAGE, offset: int = 0
    ) -> list[dict[str, Any]]:
        """One page of queue items (MA returns ``items[offset:offset + limit]``)."""
        result = await self.command(
            "player_queues/items", queue_id=queue_id, limit=limit, offset=offset
        )
        return list(result or [])

    async def queue_items_all(self, queue_id: str, max_items: int) -> list[dict[str, Any]]:
        """Every item of a queue, page by page.

        Raises ``QueueTooLargeError`` when the queue holds more than
        ``max_items`` items.
        """
        items: list[dict[str, Any]] = []
        for _ in range(max_items // QUEUE_PAGE + 2):
            page = await self.queue_items(queue_id, QUEUE_PAGE, len(items))
            items.extend(page)
            if len(items) > max_items:
                raise QueueTooLargeError(f"queue {queue_id} has more than {max_items} items")
            if len(page) < QUEUE_PAGE:
                return items
        raise QueueTooLargeError(f"queue {queue_id} has more than {max_items} items")

    async def active_queue(self, player_id: str) -> dict[str, Any] | None:
        return await self.command("player_queues/get_active_queue", player_id=player_id)

    async def play_media(self, queue_id: str, media: Any, option: str) -> None:
        await self.command("player_queues/play_media", queue_id=queue_id, media=media, option=option)

    async def play_index(self, queue_id: str, index: int | str, seek_position: int = 0) -> None:
        await self.command(
            "player_queues/play_index",
            queue_id=queue_id,
            index=index,
            seek_position=int(seek_position),
        )

    async def queue_stop(self, queue_id: str) -> None:
        await self.command("player_queues/stop", queue_id=queue_id)

    async def queue_resume(self, queue_id: str) -> None:
        await self.command("player_queues/resume", queue_id=queue_id)

    async def queue_repeat(self, queue_id: str, repeat_mode: str) -> None:
        await self.command("player_queues/repeat", queue_id=queue_id, repeat_mode=repeat_mode)

    async def queue_clear(self, queue_id: str) -> None:
        await self.command("player_queues/clear", queue_id=queue_id)

    async def delete_item(self, queue_id: str, item_id: str) -> None:
        await self.command("player_queues/delete_item", queue_id=queue_id, item_id_or_index=item_id)
