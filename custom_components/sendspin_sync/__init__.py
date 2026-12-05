"""Sendspin Sync: per-player Sendspin delay in Music Assistant + mic calibration card."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import voluptuous as vol
from aiohttp import web

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import (
    CARD_FILE,
    CONF_SIGNAL_BASE_URL,
    CONF_TOKEN,
    CONF_URL,
    DOMAIN,
    SERVICE_REFRESH,
    SERVICE_SOLO,
    SERVICE_START,
    SERVICE_STOP,
    SERVICE_VOLUME,
    STATIC_URL,
    VERSION,
)
from .coordinator import SendspinSyncCoordinator
from .number import delay_unique_id
from .core import signals
from .core.ma_client import MaClient, MaError
from .core.session import SIGNAL_PATH, SessionError, SessionManager

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.NUMBER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class RuntimeData:
    client: MaClient
    coordinator: SendspinSyncCoordinator
    sessions: SessionManager


type SendspinSyncConfigEntry = ConfigEntry[RuntimeData]


def _runtime(hass: HomeAssistant) -> RuntimeData:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        return entry.runtime_data
    raise HomeAssistantError("Sendspin Sync is not configured yet (Music Assistant token missing)")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register frontend, signal view, websocket API and services once."""
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)]
    )
    # version plus content hash: a changed card is picked up by a hard refresh
    tag = await hass.async_add_executor_job(_frontend_tag)
    add_extra_js_url(hass, f"{STATIC_URL}/{CARD_FILE}?v={VERSION}-{tag}")
    hass.http.register_view(SignalView())
    websocket_api.async_register_command(hass, ws_state)
    websocket_api.async_register_command(hass, ws_measurements)
    websocket_api.async_register_command(hass, ws_save_measurement)
    websocket_api.async_register_command(hass, ws_delete_measurement)
    websocket_api.async_register_command(hass, ws_log_attempt)
    websocket_api.async_register_command(hass, ws_attempts)
    _register_services(hass)
    return True


def _frontend_tag() -> str:
    digest = hashlib.sha1()
    for path in sorted((Path(__file__).parent / "frontend").glob("*.js")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:8]


async def async_setup_entry(hass: HomeAssistant, entry: SendspinSyncConfigEntry) -> bool:
    client = MaClient(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_TOKEN])
    coordinator = SendspinSyncCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    sessions = SessionManager(client, signal_base_url(hass, entry))
    entry.runtime_data = RuntimeData(client, coordinator, sessions)
    entry.async_create_background_task(
        hass, get_signal(hass, DEFAULT_MEASURE_SIGNAL), "sendspin_sync signal"
    )

    async def _restore_on_stop(_event: Any) -> None:
        await _safe_stop(sessions)

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _restore_on_stop))
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def default_signal_base_url(hass: HomeAssistant) -> str:
    """URL Music Assistant uses to fetch the test signal from Home Assistant."""
    try:
        return get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError:
        return "http://127.0.0.1:8123"


def signal_base_url(hass: HomeAssistant, entry: ConfigEntry) -> str:
    return (
        entry.options.get(CONF_SIGNAL_BASE_URL)
        or entry.data.get(CONF_SIGNAL_BASE_URL)
        or default_signal_base_url(hass)
    )


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SendspinSyncConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting a device whose Sendspin player Music Assistant no longer knows.

    Sendspin 9 clients get a new identity, so after an upgrade the old player
    stays behind as an unavailable device until the user removes it.
    """
    known = {p.target_id for p in entry.runtime_data.coordinator.data.players.values()}
    return not any(domain == DOMAIN and ident in known for domain, ident in device.identifiers)


async def _safe_stop(sessions: SessionManager) -> None:
    try:
        await sessions.stop()
    except (MaError, SessionError) as err:
        _LOGGER.warning("Could not restore calibration session: %s", err)


async def async_unload_entry(hass: HomeAssistant, entry: SendspinSyncConfigEntry) -> bool:
    await _safe_stop(entry.runtime_data.sessions)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


# --- test signal -------------------------------------------------------------


_SIGNAL_CACHE: dict[str, tuple[bytes, str]] = {}
_SIGNAL_LOCK = asyncio.Lock()


MEASURE_SIGNALS = ("musical", "soft", "noise")
DEFAULT_MEASURE_SIGNAL = "musical"


def signal_tag(name: str) -> str:
    """Version tag for a signal URL without rendering it: the output is
    deterministic for an integration version and numpy version."""
    try:
        import numpy

        npv = numpy.__version__
    except ImportError:
        npv = "none"
    return hashlib.sha1(f"{VERSION}-{name}-{npv}".encode()).hexdigest()[:12]


async def get_signal(hass: HomeAssistant, name: str) -> tuple[bytes, str]:
    """Rendered signal and its tag (rendered once, in the executor)."""
    async with _SIGNAL_LOCK:
        if name not in _SIGNAL_CACHE:
            data = await hass.async_add_executor_job(signals.render, name)
            _SIGNAL_CACHE[name] = (data, signal_tag(name))
        return _SIGNAL_CACHE[name]


class SignalView(HomeAssistantView):
    """Serves the deterministic test signals. No auth: MA fetches them."""

    url = SIGNAL_PATH + "{name}"
    name = "api:sendspin_sync:signal"
    requires_auth = False

    async def get(self, request: web.Request, name: str) -> web.Response:
        base = name.removesuffix(".wav")
        if not name.endswith(".wav") or base not in signals.SIGNALS:
            return web.Response(status=404)
        data, _tag = await get_signal(request.app["hass"], base)
        return web.Response(
            body=data,
            content_type="audio/wav",
            # the browser asks for ?v=<content tag>, so it can cache forever
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )


# --- measurement history -------------------------------------------------------

STORE_KEY = f"{DOMAIN}.measurements"
MAX_SESSIONS = 200


def _store(hass: HomeAssistant) -> Store:
    if (store := hass.data.get(STORE_KEY)) is None:
        store = hass.data[STORE_KEY] = Store(hass, 1, STORE_KEY)
    return store


async def _load_sessions(hass: HomeAssistant) -> list[dict[str, Any]]:
    data = await _store(hass).async_load() or {}
    return list(data.get("sessions", []))


@websocket_api.websocket_command({vol.Required("type"): "sendspin_sync/measurements"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_measurements(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    connection.send_result(msg["id"], {"sessions": await _load_sessions(hass)})


_RESULT_SCHEMA = vol.Schema(
    {
        vol.Required("target_id"): str,
        vol.Optional("player_id"): str,
        vol.Optional("name"): str,
        vol.Required("intrinsic_ms"): vol.Coerce(float),
        vol.Optional("quality"): vol.In(["good", "ok", "poor"]),
        vol.Optional("n"): int,
        vol.Optional("mad"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("delay_ms"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("snr_db"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("rejected"): vol.Any(None, {str: int}),
    },
    extra=vol.REMOVE_EXTRA,
)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "sendspin_sync/save_measurement",
        vol.Required("session"): {
            vol.Required("id"): str,
            vol.Required("ts"): vol.Coerce(float),
            vol.Optional("group_id"): str,
            vol.Optional("drift_ppm"): vol.Any(None, vol.Coerce(float)),
            vol.Optional("residual_ms"): vol.Any(None, vol.Coerce(float)),
            vol.Optional("checked"): vol.Any(None, bool),
            vol.Optional("check_diff_ms"): vol.Any(None, vol.Coerce(float)),
            vol.Optional("floor_db"): vol.Any(None, vol.Coerce(float)),
            vol.Optional("signal"): vol.Any(None, str),
            vol.Required("results"): [_RESULT_SCHEMA],
        },
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_measurement(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    sessions = [s for s in await _load_sessions(hass) if s.get("id") != msg["session"]["id"]]
    sessions.append(msg["session"])
    sessions = sessions[-MAX_SESSIONS:]
    await _store(hass).async_save({"sessions": sessions})
    connection.send_result(msg["id"], {"count": len(sessions)})


ATTEMPTS_KEY = f"{DOMAIN}.attempts"
MAX_ATTEMPTS = 30


def _attempt_store(hass: HomeAssistant) -> Store:
    if (store := hass.data.get(ATTEMPTS_KEY)) is None:
        store = hass.data[ATTEMPTS_KEY] = Store(hass, 1, ATTEMPTS_KEY)
    return store


@websocket_api.websocket_command(
    {vol.Required("type"): "sendspin_sync/log_attempt", vol.Required("attempt"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_log_attempt(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Keep the last calibration attempts (per-window statistics) for troubleshooting."""
    attempt = msg["attempt"]
    if len(json.dumps(attempt, default=str)) > 400_000:
        connection.send_error(msg["id"], "too_large", "attempt log too large")
        return
    store = _attempt_store(hass)
    data = await store.async_load() or {}
    attempts = (list(data.get("attempts", [])) + [attempt])[-MAX_ATTEMPTS:]
    await store.async_save({"attempts": attempts})
    connection.send_result(msg["id"], {"count": len(attempts)})


@websocket_api.websocket_command({vol.Required("type"): "sendspin_sync/attempts"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_attempts(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    data = await _attempt_store(hass).async_load() or {}
    connection.send_result(msg["id"], {"attempts": data.get("attempts", [])})


@websocket_api.websocket_command(
    {vol.Required("type"): "sendspin_sync/delete_measurement", vol.Required("session_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_measurement(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    sessions = [s for s in await _load_sessions(hass) if s.get("id") != msg["session_id"]]
    await _store(hass).async_save({"sessions": sessions})
    connection.send_result(msg["id"], {"count": len(sessions)})


# --- websocket ---------------------------------------------------------------


def _state_payload(hass: HomeAssistant, rt: RuntimeData) -> dict[str, Any]:
    registry = er.async_get(hass)
    data = rt.coordinator.data
    groups = []
    for group in data.groups:
        members = []
        for member_id in group.members:
            player = data.players.get(member_id)
            if player is None:
                members.append({"player_id": member_id, "name": member_id, "sendspin": False})
                continue
            entity_id = registry.async_get_entity_id(
                "number", DOMAIN, delay_unique_id(player.target_id)
            )
            members.append(
                {
                    "player_id": player.player_id,
                    "target_id": player.target_id,
                    "name": player.name,
                    "sendspin": True,
                    "available": player.available,
                    "volume_level": player.volume_level,
                    "volume_muted": player.volume_muted,
                    "delay_supported": player.delay_supported,
                    "delay_ms": player.delay_ms,
                    "delay_status": player.delay_status,
                    "entity_id": entity_id,
                    "other_groups": [
                        g.name
                        for g in data.groups
                        if g.group_id in player.groups and g.group_id != group.group_id
                    ],
                }
            )
        groups.append(
            {
                "group_id": group.group_id,
                "name": group.name,
                "available": group.available,
                "playback_state": group.playback_state,
                "members": members,
            }
        )
    session = rt.sessions.session
    return {
        "configured": True,
        "last_update_success": rt.coordinator.last_update_success,
        "groups": groups,
        "session": session.as_dict() if session else None,
        "last_report": rt.sessions.last_report,
        "signals": {
            name: {
                "url": f"{SIGNAL_PATH}{name}.wav?v={signal_tag(name)}",
                **signals.SIGNAL_INFO[name],
            }
            for name in MEASURE_SIGNALS
        },
        "default_signal": DEFAULT_MEASURE_SIGNAL,
    }


@websocket_api.websocket_command(
    {vol.Required("type"): "sendspin_sync/state", vol.Optional("refresh", default=False): bool}
)
@websocket_api.async_response
async def ws_state(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    try:
        rt = _runtime(hass)
    except HomeAssistantError:
        connection.send_result(msg["id"], {"configured": False, "groups": [], "session": None})
        return
    if msg["refresh"]:
        await rt.coordinator.async_refresh()
    rt.sessions.touch()
    connection.send_result(msg["id"], _state_payload(hass, rt))


# --- services ----------------------------------------------------------------


def _register_services(hass: HomeAssistant) -> None:
    async def run(coro) -> ServiceResponse:
        try:
            result = await coro
        except SessionError as err:
            raise HomeAssistantError(str(err)) from err
        except MaError as err:
            raise HomeAssistantError(f"Music Assistant: {err}") from err
        if isinstance(result, dict):
            return result
        return {"session": result.as_dict() if result else None}

    async def start(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass)
        signal = call.data.get("signal", DEFAULT_MEASURE_SIGNAL)
        return await run(
            rt.sessions.start(
                call.data["group_id"],
                None if signal == "none" else signal,
                call.data.get("volume"),
                call.data.get("solo"),
            )
        )

    async def solo(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass)
        return await run(rt.sessions.solo(call.data.get("group_id"), call.data.get("player_id")))

    async def volume(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass)
        return await run(rt.sessions.set_volume(call.data.get("group_id"), call.data["volume"]))

    async def stop(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass)
        result = await run(rt.sessions.stop(call.data.get("group_id")))
        await rt.coordinator.async_request_refresh()
        return result

    async def refresh(call: ServiceCall) -> None:
        await _runtime(hass).coordinator.async_refresh()

    volume_schema = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))
    hass.services.async_register(
        DOMAIN,
        SERVICE_START,
        start,
        vol.Schema(
            {
                vol.Required("group_id"): cv.string,
                vol.Optional("signal", default="musical"): vol.In(
                    ["musical", "soft", "noise", "pad", "chirp", "clicks", "none"]
                ),
                vol.Optional("volume"): volume_schema,
                vol.Optional("solo"): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SOLO,
        solo,
        vol.Schema({vol.Optional("group_id"): cv.string, vol.Optional("player_id"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_VOLUME,
        volume,
        vol.Schema({vol.Optional("group_id"): cv.string, vol.Required("volume"): volume_schema}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP,
        stop,
        vol.Schema({vol.Optional("group_id"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(DOMAIN, SERVICE_REFRESH, refresh, vol.Schema({}))
