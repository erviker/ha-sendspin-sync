"""Config, reauth, reconfigure and options flows for Sendspin Sync.

Primary path: "Log in with Music Assistant". The user's browser is sent to the
MA login page (external step) with a return URL pointing at this integration's
callback view. MA redirects back with a short-lived session token, which is
exchanged for a long-lived token. Manual token entry stays as a fallback.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import web

from homeassistant.components.http import HomeAssistantView, current_request
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_SCAN_INTERVAL,
    CONF_SIGNAL_BASE_URL,
    CONF_TOKEN,
    CONF_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .core.auth import (
    CALLBACK_PATH,
    NotAdminError,
    callback_url,
    exchange_code,
    login_url,
    redirect_category,
    server_info,
)
from .core.ma_client import MaAuthError, MaClient, MaConnectionError, MaError

_LOGGER = logging.getLogger(__name__)

MA_INTEGRATION_DOMAIN = "music_assistant"
CONF_MA_BROWSER_URL = "ma_browser_url"
CONF_HA_URL = "ha_url"
CONF_CODE = "code"
PENDING_KEY = f"{DOMAIN}_pending_logins"
VIEW_KEY = f"{DOMAIN}_auth_view"


def suggested_url(hass: HomeAssistant) -> str:
    """Pre-fill the MA API URL from an existing Music Assistant integration entry."""
    for entry in hass.config_entries.async_entries(MA_INTEGRATION_DOMAIN):
        url = entry.data.get("url")
        if url:
            return str(url).rstrip("/")
    return DEFAULT_URL


def suggested_ha_url(hass: HomeAssistant, info: Mapping[str, Any]) -> str:
    """Home Assistant URL the browser returns to after the MA login.

    The browser must reach MA's login page anyway, and MA trusts private
    addresses for every login method, so prefer the first candidate MA trusts:
    the configured internal URL, HA's local IP address, the address the
    browser is using now. Otherwise the first candidate.
    """
    candidates: list[str] = []
    try:
        candidates.append(
            get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
        )
    except NoURLAvailableError:
        pass
    api = hass.config.api
    if api is not None and api.local_ip:
        candidates.append(f"{'https' if api.use_ssl else 'http'}://{api.local_ip}:{api.port}")
    if (request := current_request.get()) is not None:
        candidates.append(str(request.url.origin()))
    candidates = list(dict.fromkeys(c.rstrip("/") for c in candidates))
    for candidate in candidates:
        category = redirect_category(
            callback_url(candidate, "x"), info.get("base_url"), info.get("external_url")
        )
        if category == "trusted":
            return candidate
    return candidates[0] if candidates else "http://homeassistant.local:8123"


async def validate(hass: HomeAssistant, url: str, token: str) -> str | None:
    """Return an error key, or None when MA accepts the token."""
    client = MaClient(async_get_clientsession(hass), url, token)
    try:
        await client.players()
        me = await client.command("auth/me")
    except MaAuthError:
        return "invalid_auth"
    except MaConnectionError:
        return "cannot_connect"
    except MaError:
        _LOGGER.exception("Unexpected Music Assistant response")
        return "unknown"
    if (me or {}).get("role") not in (None, "admin"):
        return "not_admin"
    return None


class MaLoginCallbackView(HomeAssistantView):
    """Receives the browser redirect from the MA login page and resumes the flow."""

    url = CALLBACK_PATH
    name = "api:sendspin_sync:auth_callback"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        state = request.query.get("state", "")
        code = request.query.get("code", "")
        pending = hass.data.get(PENDING_KEY, {})
        flow_id = pending.pop(state, None) if state and code else None
        if flow_id is None:
            return web.Response(
                status=400,
                content_type="text/html",
                text="<html><body><p>Unknown or expired login request. "
                "Start the setup again in Home Assistant.</p></body></html>",
            )
        await hass.config_entries.flow.async_configure(flow_id=flow_id, user_input={CONF_CODE: code})
        return web.Response(
            content_type="text/html",
            text="<html><head><title>Sendspin Sync</title></head><body>"
            "<p>Logged in. You can close this window and return to Home Assistant.</p>"
            "<script>window.close()</script></body></html>",
        )


@callback
def _ensure_view(hass: HomeAssistant) -> None:
    if not hass.data.get(VIEW_KEY):
        hass.http.register_view(MaLoginCallbackView())
        hass.data[VIEW_KEY] = True
    hass.data.setdefault(PENDING_KEY, {})


def _token_selector() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class SendspinSyncConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._url: str | None = None
        self._info: dict[str, Any] = {}
        self._code: str | None = None
        self._state: str | None = None
        self._login_errors: dict[str, str] = {}
        self._placeholders: dict[str, str] = {}

    # --- entry points -------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            try:
                self._info = await server_info(async_get_clientsession(self.hass), url)
            except MaError:
                errors["base"] = "cannot_connect"
            else:
                self._url = url
                return await self.async_step_method()
        default = (user_input or {}).get(CONF_URL) or self._current_url() or suggested_url(self.hass)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_URL, default=default): str}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user({CONF_URL: self._get_reauth_entry().data[CONF_URL]})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_user(user_input)

    def _current_url(self) -> str | None:
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry().data[CONF_URL]
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry().data[CONF_URL]
        return None

    async def async_step_method(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="method", menu_options=["login", "manual"])

    # --- browser login ------------------------------------------------------

    async def async_step_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = self._login_errors
        self._login_errors = {}
        ma_default = (
            self._info.get("external_url") or self._info.get("base_url") or self._url or ""
        ).rstrip("/")
        if user_input is not None:
            ma_browser = user_input[CONF_MA_BROWSER_URL].rstrip("/")
            ha_url = user_input[CONF_HA_URL].rstrip("/")
            _ensure_view(self.hass)
            self._state = secrets.token_urlsafe(32)
            self.hass.data[PENDING_KEY][self._state] = self.flow_id
            return_url = callback_url(ha_url, self._state)
            _LOGGER.debug(
                "MA login return URL %s is %s for MA",
                return_url.split("?")[0],
                redirect_category(return_url, self._info.get("base_url"), self._info.get("external_url")),
            )
            return self.async_external_step(step_id="authorize", url=login_url(ma_browser, return_url))
        return self.async_show_form(
            step_id="login",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MA_BROWSER_URL, default=ma_default): str,
                    vol.Required(
                        CONF_HA_URL, default=suggested_ha_url(self.hass, self._info)
                    ): str,
                }
            ),
            errors=errors,
            description_placeholders={"version": str(self._info.get("server_version", "?"))},
        )

    async def async_step_authorize(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Called by the callback view with the code from MA."""
        self._code = (user_input or {}).get(CONF_CODE)
        return self.async_external_step_done(next_step_id="finish")

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._state:
            self.hass.data.get(PENDING_KEY, {}).pop(self._state, None)
        if not self._code or not self._url:
            self._login_errors = {"base": "login_failed"}
            return await self.async_step_login()
        try:
            result = await exchange_code(async_get_clientsession(self.hass), self._url, self._code)
        except NotAdminError:
            self._login_errors = {"base": "not_admin"}
            return await self.async_step_login()
        except MaAuthError:
            self._login_errors = {"base": "login_failed"}
            return await self.async_step_login()
        except MaError:
            _LOGGER.exception("Token exchange with Music Assistant failed")
            self._login_errors = {"base": "unknown"}
            return await self.async_step_login()
        finally:
            self._code = None
        for warning in result.warnings:
            _LOGGER.warning("Music Assistant token cleanup: %s", warning)
        return await self._finish(result.token)

    # --- manual token -------------------------------------------------------

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await validate(self.hass, self._url or "", user_input[CONF_TOKEN])
            if error is None:
                return await self._finish(user_input[CONF_TOKEN])
            errors["base"] = error
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): _token_selector()}),
            errors=errors,
        )

    # --- common -------------------------------------------------------------

    async def _finish(self, token: str) -> ConfigFlowResult:
        data = {CONF_URL: self._url, CONF_TOKEN: token}
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data_updates=data
            )
        return self.async_create_entry(title="Sendspin Sync", data=data)

    @callback
    def async_remove(self) -> None:
        if self._state:
            self.hass.data.get(PENDING_KEY, {}).pop(self._state, None)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SendspinSyncOptionsFlow()


class SendspinSyncOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = {CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            base = (user_input.get(CONF_SIGNAL_BASE_URL) or "").strip().rstrip("/")
            if base:
                data[CONF_SIGNAL_BASE_URL] = base
            return self.async_create_entry(data=data)

        from . import default_signal_base_url  # avoid import cycle at module load

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_SIGNAL_BASE_URL,
                    description={
                        "suggested_value": options.get(
                            CONF_SIGNAL_BASE_URL, default_signal_base_url(self.hass)
                        )
                    },
                ): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
