"""Polls MA for sync groups, Sendspin players and their static delays."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .core.ma_client import MaAuthError, MaClient, MaError
from .core.model import (
    SendspinPlayer,
    SyncGroup,
    build_groups,
    build_sendspin_players,
    delay_status,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class SyncData:
    groups: list[SyncGroup] = field(default_factory=list)
    players: dict[str, SendspinPlayer] = field(default_factory=dict)


class SendspinSyncCoordinator(DataUpdateCoordinator[SyncData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: MaClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client

    async def _async_update_data(self) -> SyncData:
        try:
            raw = await self.client.players()
            groups = build_groups(raw)
            players = build_sendspin_players(raw, groups)

            async def fill(player: SendspinPlayer) -> None:
                if not player.target_available:
                    # asking MA about an output it cannot reach only logs errors there
                    player.delay_supported, player.delay_ms = False, None
                    player.delay_status = "offline"
                    return
                try:
                    supported, value = await self.client.get_delay(player.target_id)
                except MaAuthError:
                    raise
                except MaError as err:
                    _LOGGER.debug("Delay for %s unavailable: %s", player.target_id, err)
                    supported, value = False, None
                player.delay_supported = supported
                player.delay_ms = value
                player.delay_status = delay_status(player)

            await asyncio.gather(*(fill(p) for p in players.values()))
        except MaAuthError as err:
            raise ConfigEntryAuthFailed("Music Assistant rejected the token") from err
        except MaError as err:
            raise UpdateFailed(f"Music Assistant: {err}") from err
        self._update_unsupported_issue(players)
        return SyncData(groups=groups, players=players)

    def _update_unsupported_issue(self, players: dict[str, SendspinPlayer]) -> None:
        """Raise a repair issue for online players that do not offer a delay."""
        names = sorted(p.name for p in players.values() if p.delay_status == "unsupported")
        if not names:
            ir.async_delete_issue(self.hass, DOMAIN, "delay_unsupported")
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            "delay_unsupported",
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="delay_unsupported",
            translation_placeholders={"players": ", ".join(names)},
        )
