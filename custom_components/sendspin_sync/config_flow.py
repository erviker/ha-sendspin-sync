"""Config, reauth, reconfigure and options flows for Sendspin Sync."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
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
from .core.ma_client import MaAuthError, MaClient, MaConnectionError, MaError

_LOGGER = logging.getLogger(__name__)

MA_INTEGRATION_DOMAIN = "music_assistant"


def suggested_url(hass: HomeAssistant) -> str:
    """Pre-fill the MA URL from an existing Music Assistant integration entry."""
    for entry in hass.config_entries.async_entries(MA_INTEGRATION_DOMAIN):
        url = entry.data.get("url")
        if url:
            return str(url).rstrip("/")
    return DEFAULT_URL


async def validate(hass: HomeAssistant, url: str, token: str) -> str | None:
    """Return an error key, or None when MA accepts the token."""
    client = MaClient(async_get_clientsession(hass), url, token)
    try:
        await client.players()
    except MaAuthError:
        return "invalid_auth"
    except MaConnectionError:
        return "cannot_connect"
    except MaError:
        _LOGGER.exception("Unexpected Music Assistant response")
        return "unknown"
    return None


def _token_selector() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class SendspinSyncConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            error = await validate(self.hass, url, user_input[CONF_TOKEN])
            if error is None:
                return self.async_create_entry(
                    title="Sendspin Sync",
                    data={CONF_URL: url, CONF_TOKEN: user_input[CONF_TOKEN]},
                )
            errors["base"] = error
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_URL,
                    default=(user_input or {}).get(CONF_URL, suggested_url(self.hass)),
                ): str,
                vol.Required(CONF_TOKEN): _token_selector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            error = await validate(self.hass, entry.data[CONF_URL], user_input[CONF_TOKEN])
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: user_input[CONF_TOKEN]}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): _token_selector()}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            error = await validate(self.hass, url, user_input[CONF_TOKEN])
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_URL: url, CONF_TOKEN: user_input[CONF_TOKEN]}
                )
            errors["base"] = error
        schema = vol.Schema(
            {
                vol.Required(CONF_URL, default=entry.data[CONF_URL]): str,
                vol.Required(CONF_TOKEN): _token_selector(),
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)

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
