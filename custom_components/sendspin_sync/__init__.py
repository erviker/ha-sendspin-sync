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
from homeassistant.components.http import KEY_AUTHENTICATED, HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import (
    CARD_FILE,
    CONF_SIGNAL_BASE_URL,
    CONF_TOKEN,
    CONF_TOKEN_CREATED,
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
from .core.auth import TOKEN_NAME, insecure_url, revoke_own_token, token_name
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
    websocket_api.async_register_command(hass, ws_keepalive)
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
    # first numpy import (for signal_tag) off the event loop
    await hass.async_add_executor_job(signal_tag, DEFAULT_MEASURE_SIGNAL)

    async def prepare_signal(name: str) -> None:
        await ensure_signal(hass, name)

    sessions = SessionManager(client, signal_base_url(hass, entry), prepare_signal=prepare_signal)
    entry.runtime_data = RuntimeData(client, coordinator, sessions)
    _update_insecure_issue(hass, entry)

    async def _prerender(_hass: HomeAssistant) -> None:
        # once per integration version (cached on disk), a few MB, after startup
        if not await hass.async_add_executor_job(signal_path(hass, DEFAULT_MEASURE_SIGNAL).is_file):
            entry.async_create_background_task(
                hass, ensure_signal(hass, DEFAULT_MEASURE_SIGNAL), "sendspin_sync signal"
            )

    entry.async_on_unload(async_at_started(hass, _prerender))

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


def _update_insecure_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Repair issue while the admin token travels to MA over plain HTTP."""
    url = entry.data[CONF_URL]
    if not insecure_url(url):
        ir.async_delete_issue(hass, DOMAIN, "insecure_connection")
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        "insecure_connection",
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="insecure_connection",
        translation_placeholders={"url": url},
        learn_more_url="https://github.com/erviker/ha-sendspin-sync#security",
    )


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


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Best effort: revoke the MA token if this integration created it."""
    ir.async_delete_issue(hass, DOMAIN, "insecure_connection")
    name = token_name(await instance_id.async_get(hass))
    try:
        revoked = await revoke_own_token(
            async_get_clientsession(hass),
            entry.data[CONF_URL],
            entry.data[CONF_TOKEN],
            entry.data.get(CONF_TOKEN_CREATED),  # None: entry from 0.3.2 or older
            (name, TOKEN_NAME),
        )
    except Exception:  # noqa: BLE001 - removal must never fail on this
        _LOGGER.debug("Could not revoke the Music Assistant token", exc_info=False)
        return
    if revoked:
        _LOGGER.info("Revoked the Music Assistant token of the removed entry")


# --- test signal -------------------------------------------------------------


MEASURE_SIGNALS = ("musical", "soft", "noise")
DEFAULT_MEASURE_SIGNAL = "musical"
_SIGNAL_LOCKS: dict[str, asyncio.Lock] = {}


def signal_tag(name: str) -> str:
    """Version tag for a signal URL without rendering it: the output is
    deterministic for an integration version and numpy version."""
    try:
        import numpy

        npv = numpy.__version__
    except ImportError:
        npv = "none"
    return hashlib.sha1(f"{VERSION}-{name}-{npv}".encode()).hexdigest()[:12]


def signal_path(hass: HomeAssistant, name: str) -> Path:
    """Rendered signal on disk (``.cache`` is regenerable, not backed up)."""
    return Path(hass.config.path(".cache", DOMAIN, f"{name}-{signal_tag(name)}.wav"))


def _render_signal_file(name: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob(f"{name}-*.wav"):
        if old != path:
            old.unlink(missing_ok=True)
    signals.render_to_file(name, path)


async def ensure_signal(hass: HomeAssistant, name: str) -> Path:
    """Render a signal to disk once (streamed, a few MB of memory)."""
    path = signal_path(hass, name)
    lock = _SIGNAL_LOCKS.setdefault(name, asyncio.Lock())
    async with lock:
        if not await hass.async_add_executor_job(path.is_file):
            await hass.async_add_executor_job(_render_signal_file, name, path)
    return path


class SignalView(HomeAssistantView):
    """Serves the deterministic test signals.

    Without HA authentication only to the running session's signal URL: MA
    fetches ``…/<signal>.wav?s=<session token>``. The card fetches with its
    Home Assistant credentials.
    """

    url = SIGNAL_PATH + "{name}"
    name = "api:sendspin_sync:signal"
    requires_auth = False

    async def get(self, request: web.Request, name: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        base = name.removesuffix(".wav")
        if not name.endswith(".wav") or base not in signals.SIGNALS:
            return web.Response(status=404)
        authenticated = bool(request.get(KEY_AUTHENTICATED))
        if not authenticated:
            try:
                allowed = _runtime(hass).sessions.signal_allowed(base, request.query.get("s"))
            except HomeAssistantError:
                allowed = False
            if not allowed:
                return web.Response(status=401)
        path = await ensure_signal(hass, base)
        return web.FileResponse(
            path,
            headers={
                "Content-Type": "audio/wav",
                # the card asks for ?v=<content tag>, so it can cache forever
                "Cache-Control": "private, max-age=31536000, immutable"
                if authenticated
                else "no-store",
            },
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


def _state_payload(hass: HomeAssistant, rt: RuntimeData, is_admin: bool = True) -> dict[str, Any]:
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
    report = rt.sessions.last_report
    if report is not None and not is_admin:
        # restore warnings carry MA error text: administrators only
        report = {"restored": report.get("restored"), "warnings": [], "warning_count": len(report.get("warnings") or [])}
    return {
        "configured": True,
        "last_update_success": rt.coordinator.last_update_success,
        "groups": groups,
        "session": session.as_dict() if session else None,
        "last_report": report,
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
    is_admin = connection.user.is_admin
    if msg["refresh"] and is_admin:
        # debounced: many open cards cannot hammer MA
        await rt.coordinator.async_request_refresh()
    # a passive read never extends a calibration session (see ws_keepalive)
    connection.send_result(msg["id"], _state_payload(hass, rt, is_admin))


@websocket_api.websocket_command(
    {vol.Required("type"): "sendspin_sync/keepalive", vol.Required("token"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_keepalive(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Keep the running session alive; only its starter knows the token."""
    try:
        alive = _runtime(hass).sessions.keepalive(msg["token"])
    except HomeAssistantError:
        alive = False
    connection.send_result(msg["id"], {"alive": alive})


# --- services ----------------------------------------------------------------


async def _require_admin(hass: HomeAssistant, call: ServiceCall) -> None:
    """Same rule as HA's admin services: users must be admins, automations
    and scripts without a user (context.user_id None) may call.

    ``async_register_admin_service`` cannot return responses before HA
    2025.x, and hacs.json allows 2025.1, so the check is explicit.
    """
    if call.context.user_id is None:
        return
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context)
    if not user.is_admin:
        raise Unauthorized(context=call.context)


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
        await _require_admin(hass, call)
        rt = _runtime(hass)
        signal = call.data.get("signal", DEFAULT_MEASURE_SIGNAL)
        result = await run(
            rt.sessions.start(
                call.data["group_id"],
                None if signal == "none" else signal,
                call.data.get("volume"),
                call.data.get("solo"),
            )
        )
        if (session := rt.sessions.session) is not None:
            # only the caller that started the session can keep it alive
            result["keepalive_token"] = session.keepalive_token
        return result

    async def solo(call: ServiceCall) -> ServiceResponse:
        await _require_admin(hass, call)
        rt = _runtime(hass)
        return await run(rt.sessions.solo(call.data.get("group_id"), call.data.get("player_id")))

    async def volume(call: ServiceCall) -> ServiceResponse:
        await _require_admin(hass, call)
        rt = _runtime(hass)
        return await run(rt.sessions.set_volume(call.data.get("group_id"), call.data["volume"]))

    async def stop(call: ServiceCall) -> ServiceResponse:
        await _require_admin(hass, call)
        rt = _runtime(hass)
        result = await run(rt.sessions.stop(call.data.get("group_id")))
        await rt.coordinator.async_request_refresh()
        return result

    async def refresh(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        await _runtime(hass).coordinator.async_request_refresh()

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
