"""End-to-end check of the integration inside a real Home Assistant runtime.

Runs a throwaway Home Assistant instance (temp config dir, port 18123) against
the fake Music Assistant from ``tests/fake_ma.py`` (port 18095) and drives the
config flows, entities, services, HTTP views and the MA browser-login
callback. Needs an environment with ``homeassistant`` installed, e.g.:

    docker exec -i <ha-container> sh -c 'cd /tmp/repo && python3 tests/ha_harness/harness.py'

Exit code 0 when every check passes.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))

from aiohttp import ClientSession, web  # noqa: E402

from fake_ma import FakeMa  # noqa: E402

HA_PORT = 18123
MA_PORT = 18095
MA_URL = f"http://127.0.0.1:{MA_PORT}"
HA_URL = f"http://127.0.0.1:{HA_PORT}"
FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        FAILURES.append(msg)


async def browser_login(hass, http: ClientSession, flow: dict, code: str) -> dict:
    """Follow the external step like a browser that logged in on the MA page."""
    check(flow["type"] == "external", f"external step ({flow['type']})")
    url = urlparse(flow["url"])
    return_url = parse_qs(url.query)["return_url"][0]
    check(url.path == "/login" and return_url.startswith(HA_URL), f"login url {url.path} -> {return_url.split('?')[0]}")
    # MA appends &code=<session token> (build_code_redirect_url)
    async with http.get(f"{return_url}&code={code}") as resp:
        body = await resp.text()
        check(resp.status == 200 and "window.close" in body, f"callback {resp.status}")
    progressed = hass.config_entries.flow.async_get(flow["flow_id"])
    check(progressed["step_id"] == "finish", f"flow resumed at {progressed['step_id']}")
    return await hass.config_entries.flow.async_configure(flow["flow_id"])


async def main() -> int:
    from homeassistant import bootstrap
    from homeassistant.runner import RuntimeConfig

    logging.basicConfig(level=logging.WARNING, stream=sys.stdout)
    tmp = Path(tempfile.mkdtemp(prefix="sss-harness-"))
    config = tmp / "config"
    shutil.copytree(REPO / "custom_components", config / "custom_components",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (config / "configuration.yaml").write_text(
        "homeassistant:\n  name: harness\n  time_zone: UTC\n  unit_system: metric\n"
        "  latitude: 0\n  longitude: 0\n  elevation: 0\n"
        f"  internal_url: {HA_URL}\nhttp:\n  server_port: {HA_PORT}\nlogger:\n  default: warning\n"
    )
    fake = FakeMa()
    runner = web.AppRunner(fake.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", MA_PORT).start()
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(config), skip_pip=True))
    await hass.async_start()
    await hass.async_block_till_done()
    http = ClientSession()
    try:
        flows = hass.config_entries.flow

        # --- manual fallback: wrong token, then cancel -------------------------
        f = await flows.async_init("sendspin_sync", context={"source": "user"})
        f = await flows.async_configure(f["flow_id"], {"url": "http://127.0.0.1:9"})
        check(f.get("errors") == {"base": "cannot_connect"}, "unreachable MA -> cannot_connect")
        f = await flows.async_configure(f["flow_id"], {"url": MA_URL})
        check(f["type"] == "menu" and f["menu_options"] == ["login", "manual"], "method menu")
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "manual"})
        f = await flows.async_configure(f["flow_id"], {"token": "bad"})
        check(f.get("errors") == {"base": "invalid_auth"}, "manual bad token -> invalid_auth")
        user_token = fake.add_token("user", True, "u")
        f = await flows.async_configure(f["flow_id"], {"token": user_token})
        check(f.get("errors") == {"base": "not_admin"}, "manual non-admin -> not_admin")
        flows.async_abort(f["flow_id"])

        # --- browser login ------------------------------------------------------
        f = await flows.async_init("sendspin_sync", context={"source": "user"})
        f = await flows.async_configure(f["flow_id"], {"url": MA_URL})
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "login"})
        defaults = {k.schema: k.default() for k in f["data_schema"].schema}
        check(defaults["ma_browser_url"] == fake.info["base_url"], f"MA browser url default {defaults['ma_browser_url']}")
        check(defaults["ha_url"] == HA_URL, f"HA url default {defaults['ha_url']}")
        f = await flows.async_configure(f["flow_id"], {"ma_browser_url": MA_URL, "ha_url": HA_URL})
        async with http.get(f"{HA_URL}/api/sendspin_sync/auth/callback?state=forged&code=x") as resp:
            check(resp.status == 400, f"forged state rejected ({resp.status})")
        code = fake.add_token("admin", long_lived=False, name="login")
        f = await browser_login(hass, http, f, code)
        check(f["type"] == "create_entry", f"entry created ({f['type']})")
        await hass.async_block_till_done()
        entry = hass.config_entries.async_entries("sendspin_sync")[0]
        token = entry.data["token"]
        check(token in fake.tokens and fake.tokens[token]["is_long_lived"], "stored token is long-lived")
        check(code not in fake.tokens, "login session token revoked")
        check(entry.state.value == "loaded", f"entry {entry.state}")
        check(hass.states.get("number.office_sync_delay").state == "200", "entities after login")

        # --- reauth with the same login -----------------------------------------
        del fake.tokens[token]  # token expired / revoked in MA
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        reauth = [x for x in flows.async_progress() if x["context"]["source"] == "reauth"]
        check(len(reauth) == 1, "reauth flow started on 401")
        f = await flows.async_configure(reauth[0]["flow_id"], {})
        check(f["type"] == "menu", "reauth -> method menu")
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "login"})
        f = await flows.async_configure(f["flow_id"], {"ma_browser_url": MA_URL, "ha_url": HA_URL})
        code2 = fake.add_token("admin", long_lived=False, name="login")
        f = await browser_login(hass, http, f, code2)
        check(f["type"] == "abort" and f["reason"] == "reauth_successful", f"reauth {f.get('reason')}")
        await hass.async_block_till_done()
        entry = hass.config_entries.async_entries("sendspin_sync")[0]
        check(entry.data["token"] in fake.tokens and entry.state.value == "loaded", "reloaded with new token")

        # --- reconfigure with a manual token --------------------------------------
        f = await flows.async_init("sendspin_sync", context={"source": "reconfigure", "entry_id": entry.entry_id})
        check(f["type"] == "form" and f["step_id"] == "user", "reconfigure form")
        f = await flows.async_configure(f["flow_id"], {"url": MA_URL})
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "manual"})
        manual = fake.add_token("admin", True, "manual-2")
        f = await flows.async_configure(f["flow_id"], {"token": manual})
        check(f["type"] == "abort" and f["reason"] == "reconfigure_successful", f"reconfigure {f.get('reason')}")
        await hass.async_block_till_done()
        entry = hass.config_entries.async_entries("sendspin_sync")[0]
        check(entry.data["token"] == manual and entry.state.value == "loaded", "manual token stored and loaded")

        # --- stale device removal --------------------------------------------
        from homeassistant.helpers import device_registry as dr
        from custom_components.sendspin_sync import async_remove_config_entry_device
        devreg = dr.async_get(hass)
        gone = devreg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("sendspin_sync", "gone-player")})
        live = devreg.async_get_device_by_identifier(("sendspin_sync", "ss_kitchen"), entry.entry_id)
        check(await async_remove_config_entry_device(hass, entry, gone) is True, "stale device removable")
        check(live is not None and await async_remove_config_entry_device(hass, entry, live) is False, "live device protected")

        # --- services, signal and card ----------------------------------------
        fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="playing", elapsed=12)
        await hass.services.async_call("sendspin_sync", "start_session",
                                       {"group_id": "syncgroup_one", "signal": "chirp", "volume": 20}, blocking=True)
        url = [a["media"] for c, a in fake.calls if c == "player_queues/play_media"][0]
        async with http.get(url) as resp:
            check(resp.status == 200 and (await resp.read())[:4] == b"RIFF", f"signal {resp.status}")
        async with http.get(f"{HA_URL}/sendspin_sync_static/sendspin-sync-card.js") as resp:
            check(resp.status == 200, f"card js {resp.status}")
        async with http.get(f"{HA_URL}/api/sendspin_sync/signal/noise.wav?v=x") as resp:
            body = await resp.read()
            check(resp.status == 200 and body[:4] == b"RIFF" and len(body) > 10_000_000, f"noise signal {resp.status} {len(body)}")
        from custom_components.sendspin_sync import _SIGNAL_CACHE, _load_sessions, _store
        check("noise" in _SIGNAL_CACHE, "noise signal cached with content tag")
        await _store(hass).async_save({"sessions": [{"id": "s1", "ts": 1.0, "results": []}]})
        check([x["id"] for x in await _load_sessions(hass)] == ["s1"], "measurement store round trip")
        from custom_components.sendspin_sync import _attempt_store
        await _attempt_store(hass).async_save({"attempts": [{"outcome": "aborted", "windows": []}]})
        check((await _attempt_store(hass).async_load())["attempts"][0]["outcome"] == "aborted", "attempt log store")
        r = await hass.services.async_call("sendspin_sync", "stop_session", {}, blocking=True, return_response=True)
        check(r["warnings"] == [], f"restore {r}")
        q = fake.queues["syncgroup_one"]
        check(q["state"] == "playing" and len(q["items"]) == 2, "queue restored")
        check(await hass.config_entries.async_unload(entry.entry_id), "unload")
    finally:
        await http.close()
        await hass.async_stop()
        await runner.cleanup()
        await asyncio.get_running_loop().run_in_executor(None, shutil.rmtree, tmp, True)
    print(f"{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
