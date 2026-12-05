"""One number entity per Sendspin player: MA ``sendspin_static_delay`` (ms)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SendspinSyncCoordinator
from .core.ma_client import DELAY_MAX_MS, DELAY_MIN_MS, MaError
from .core.model import SendspinPlayer

if TYPE_CHECKING:
    from . import SendspinSyncConfigEntry


def delay_unique_id(target_id: str) -> str:
    return f"{target_id}_static_delay"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SendspinSyncConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = []
        for player in coordinator.data.players.values():
            if player.target_id in known:
                continue
            known.add(player.target_id)
            new.append(SendspinDelayNumber(coordinator, player))
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class SendspinDelayNumber(CoordinatorEntity[SendspinSyncCoordinator], NumberEntity):
    """Static output delay of a Sendspin player, stored and pushed by MA."""

    _attr_has_entity_name = True
    _attr_translation_key = "static_delay"
    _attr_native_min_value = DELAY_MIN_MS
    _attr_native_max_value = DELAY_MAX_MS
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SendspinSyncCoordinator, player: SendspinPlayer) -> None:
        super().__init__(coordinator)
        self._target_id = player.target_id
        self._attr_unique_id = delay_unique_id(player.target_id)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, player.target_id)},
            name=player.name,
            manufacturer="Music Assistant",
            model="Sendspin player",
        )

    def _player(self) -> SendspinPlayer | None:
        for player in self.coordinator.data.players.values():
            if player.target_id == self._target_id:
                return player
        return None

    @property
    def available(self) -> bool:
        player = self._player()
        return super().available and player is not None and player.delay_supported

    @property
    def native_value(self) -> float | None:
        player = self._player()
        return player.delay_ms if player else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        player = self._player()
        attrs: dict[str, Any] = {"sendspin_player_id": self._target_id}
        if player is None:
            attrs["delay_status"] = "offline"
            return attrs
        attrs.update(
            ma_player_id=player.player_id,
            sync_groups=player.groups,
            delay_status=player.delay_status,
        )
        return attrs

    async def async_set_native_value(self, value: float) -> None:
        try:
            saved = await self.coordinator.client.set_delay(self._target_id, value)
        except MaError as err:
            raise HomeAssistantError(f"Could not save delay: {err}") from err
        player = self._player()
        if player:
            player.delay_ms = saved
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
