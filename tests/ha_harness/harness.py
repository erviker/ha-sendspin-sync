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


async def ha_token(hass, name: str, admin: bool) -> str:
    from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN

    user = await hass.auth.async_create_user(name, group_ids=["system-admin" if admin else "system-users"])
    refresh = await hass.auth.async_create_refresh_token(
        user, client_name=f"harness {name}", token_type=TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
    )
    return hass.auth.async_create_access_token(refresh)


class Ws:
    """Minimal Home Assistant websocket client."""

    def __init__(self, http: ClientSession, token: str) -> None:
        self.http, self.token, self.ws, self.ids = http, token, None, 0

    async def __aenter__(self):
        self.ws = await self.http.ws_connect(f"{HA_URL}/api/websocket")
        await self.ws.receive_json()
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        assert (await self.ws.receive_json())["type"] == "auth_ok"
        return self

    async def __aexit__(self, *exc):
        await self.ws.close()

    async def call(self, msg: dict) -> dict:
        self.ids += 1
        await self.ws.send_json({"id": self.ids, **msg})
        while True:
            reply = await self.ws.receive_json()
            if reply.get("id") == self.ids and reply.get("type") == "result":
                return reply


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
    # also on the container address: a non-loopback http URL for the insecure checks
    await web.TCPSite(runner, "0.0.0.0", MA_PORT).start()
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
        from homeassistant.helpers import instance_id
        from custom_components.sendspin_sync.core.auth import TOKEN_NAME, token_name
        iid = await instance_id.async_get(hass)
        check(fake.tokens[token]["name"] == token_name(iid) != TOKEN_NAME, f"per-instance token name {fake.tokens[token]['name']}")
        check(entry.data.get("token_created") is True, "created flag stored")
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
        check(entry.data.get("token_created") is False, "manual token flagged as not ours")

        # --- plain http to a LAN host: warning step and repair issue -----------
        import socket
        from homeassistant.helpers import issue_registry as ir
        lan_ip = socket.gethostbyname(socket.gethostname())
        lan_url = f"http://{lan_ip}:{MA_PORT}"
        check(not ir.async_get(hass).async_get_issue("sendspin_sync", "insecure_connection"), "no insecure issue for loopback")
        if lan_ip.startswith("127."):
            print("SKIP insecure checks: no non-loopback address")
        else:
            f = await flows.async_init("sendspin_sync", context={"source": "reconfigure", "entry_id": entry.entry_id})
            f = await flows.async_configure(f["flow_id"], {"url": lan_url})
            check(f["type"] == "form" and f["step_id"] == "insecure", f"insecure warning step ({f.get('step_id')})")
            f = await flows.async_configure(f["flow_id"], {})
            check(f["type"] == "menu", "warning acknowledged -> method menu")
            f = await flows.async_configure(f["flow_id"], {"next_step_id": "manual"})
            f = await flows.async_configure(f["flow_id"], {"token": manual})
            await hass.async_block_till_done()
            check(bool(ir.async_get(hass).async_get_issue("sendspin_sync", "insecure_connection")), "repair issue for http LAN URL")
            f = await flows.async_init("sendspin_sync", context={"source": "reconfigure", "entry_id": entry.entry_id})
            f = await flows.async_configure(f["flow_id"], {"url": MA_URL})
            check(f["type"] == "menu", "loopback URL: no warning step")
            f = await flows.async_configure(f["flow_id"], {"next_step_id": "manual"})
            f = await flows.async_configure(f["flow_id"], {"token": manual})
            await hass.async_block_till_done()
            check(not ir.async_get(hass).async_get_issue("sendspin_sync", "insecure_connection"), "repair issue cleared")
        entry = hass.config_entries.async_entries("sendspin_sync")[0]

        # --- L4: a late login callback revokes its orphaned login code ----------
        orphan = fake.add_token("admin", long_lived=False, name="login")
        async with http.get(f"{HA_URL}/api/sendspin_sync/auth/callback?state=expired&code={orphan}") as resp:
            check(resp.status == 400, f"unknown state rejected ({resp.status})")
        await hass.async_block_till_done()
        check(orphan not in fake.tokens, "orphaned login code revoked")
        keep = fake.add_token("admin", long_lived=True, name="someone's token")
        async with http.get(f"{HA_URL}/api/sendspin_sync/auth/callback?state=expired&code={keep}") as resp:
            pass
        await hass.async_block_till_done()
        check(keep in fake.tokens, "long-lived code never revoked by the callback")

        # --- stale device removal --------------------------------------------
        from homeassistant.helpers import device_registry as dr
        from custom_components.sendspin_sync import async_remove_config_entry_device
        devreg = dr.async_get(hass)
        gone = devreg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("sendspin_sync", "gone-player")})
        if hasattr(devreg, "async_get_device_by_identifier"):  # HA 2026.x
            live = devreg.async_get_device_by_identifier(("sendspin_sync", "ss_kitchen"), entry.entry_id)
        else:  # HA 2025.1
            live = devreg.async_get_device(identifiers={("sendspin_sync", "ss_kitchen")})
        check(await async_remove_config_entry_device(hass, entry, gone) is True, "stale device removable")
        check(live is not None and await async_remove_config_entry_device(hass, entry, live) is False, "live device protected")

        # --- services, signal and card ----------------------------------------
        from homeassistant.core import Context
        from homeassistant.exceptions import Unauthorized
        admin_token = await ha_token(hass, "harness-admin", True)
        viewer_token = await ha_token(hass, "harness-viewer", False)
        viewer = next(u for u in await hass.auth.async_get_users() if u.name == "harness-viewer")
        admin = next(u for u in await hass.auth.async_get_users() if u.name == "harness-admin")

        # L1: non-admin users cannot run the session services
        for service, data in (("start_session", {"group_id": "syncgroup_one", "signal": "none"}),
                              ("solo", {}), ("set_volume", {"volume": 5}), ("stop_session", {}), ("refresh", {})):
            try:
                await hass.services.async_call("sendspin_sync", service, data, blocking=True,
                                               context=Context(user_id=viewer.id))
                check(False, f"non-admin {service} rejected")
            except Unauthorized:
                check(True, f"non-admin {service} rejected")
        check(entry.runtime_data.sessions.session is None, "no session after rejected calls")

        fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="playing", elapsed=12)
        r = await hass.services.async_call("sendspin_sync", "start_session",
                                           {"group_id": "syncgroup_one", "signal": "chirp", "volume": 20},
                                           blocking=True, return_response=True, context=Context(user_id=admin.id))
        keepalive = r.get("keepalive_token")
        check(bool(keepalive) and keepalive not in str(r["session"]), "start returns the keepalive token to its caller")
        url = [a["media"] for c, a in fake.calls if c == "player_queues/play_media"][0]
        signal_dir = Path(hass.config.path(".cache", "sendspin_sync"))
        cached = lambda pattern: hass.async_add_executor_job(lambda: list(signal_dir.glob(pattern)))
        check(bool(await cached("chirp-*.wav")), "signal rendered to the cache dir before play")
        async with http.get(url) as resp:
            check(resp.status == 200 and (await resp.read())[:4] == b"RIFF", f"signal with session token {resp.status}")
            check(resp.headers.get("Cache-Control") == "no-store", "MA copy not cached")
        bare = url.split("?")[0]
        for probe in (bare, bare + "?s=wrong", bare.replace("chirp", "noise") + "?" + url.split("?")[1]):
            async with http.get(probe) as resp:
                check(resp.status == 401, f"signal without a valid token -> {resp.status}")
        async with http.get(f"{HA_URL}/sendspin_sync_static/sendspin-sync-card.js") as resp:
            check(resp.status == 200, f"card js {resp.status}")
        async with http.get(f"{HA_URL}/api/sendspin_sync/signal/noise.wav?v=x",
                            headers={"Authorization": f"Bearer {viewer_token}"}) as resp:
            body = await resp.read()
            check(resp.status == 200 and body[:4] == b"RIFF" and len(body) > 10_000_000, f"noise signal for a HA user {resp.status} {len(body)}")
        check(len(await cached("noise-*.wav")) == 1, "noise signal cached on disk")
        from custom_components.sendspin_sync import _load_sessions, _store

        # M4 + L6: passive reads never extend the session; refresh is admin only and debounced
        rt = entry.runtime_data
        rt.sessions.session.last_activity = 0.0
        async with Ws(http, admin_token) as aws, Ws(http, viewer_token) as vws:
            st = await aws.call({"type": "sendspin_sync/state"})
            check(st["success"] and st["result"]["session"]["group_id"] == "syncgroup_one", "state as admin")
            check(keepalive not in str(st["result"]) and rt.sessions.session.signal_token not in str(st["result"]), "state carries no session secrets")
            await vws.call({"type": "sendspin_sync/state"})
            check(rt.sessions.session.last_activity == 0.0, "passive state polls do not touch the session")
            r1 = await aws.call({"type": "sendspin_sync/keepalive", "token": "wrong"})
            check(r1["result"] == {"alive": False} and rt.sessions.session.last_activity == 0.0, "wrong keepalive token ignored")
            r2 = await vws.call({"type": "sendspin_sync/keepalive", "token": keepalive})
            check(not r2["success"], "keepalive requires admin")
            r3 = await aws.call({"type": "sendspin_sync/keepalive", "token": keepalive})
            check(r3["result"] == {"alive": True} and rt.sessions.session.last_activity > 0, "starter keepalive extends the session")

            polls = lambda: sum(1 for c, _ in fake.calls if c == "players/all")
            before = polls()
            await vws.call({"type": "sendspin_sync/state", "refresh": True})
            check(polls() == before, "non-admin refresh does not poll MA")
            for _ in range(3):
                await aws.call({"type": "sendspin_sync/state", "refresh": True})
            check(polls() - before <= 2, f"admin refresh debounced ({polls() - before} polls for 3 requests)")

            rt.sessions.last_report = {"restored": True, "warnings": ["volume x: Music Assistant detail"]}
            st_v = await vws.call({"type": "sendspin_sync/state"})
            st_a = await aws.call({"type": "sendspin_sync/state"})
            check(st_v["result"]["last_report"] == {"restored": True, "warnings": [], "warning_count": 1}, "restore detail hidden from non-admins")
            check(st_a["result"]["last_report"]["warnings"] == ["volume x: Music Assistant detail"], "restore detail shown to admins")
            rt.sessions.last_report = None
        await _store(hass).async_save({"sessions": [{"id": "s1", "ts": 1.0, "results": []}]})
        check([x["id"] for x in await _load_sessions(hass)] == ["s1"], "measurement store round trip")
        from custom_components.sendspin_sync import _attempt_store
        await _attempt_store(hass).async_save({"attempts": [{"outcome": "aborted", "windows": []}]})
        check((await _attempt_store(hass).async_load())["attempts"][0]["outcome"] == "aborted", "attempt log store")
        r = await hass.services.async_call("sendspin_sync", "stop_session", {}, blocking=True, return_response=True)
        check(r["warnings"] == [], f"restore {r}")
        q = fake.queues["syncgroup_one"]
        check(q["state"] == "playing" and len(q["items"]) == 2, "queue restored")
        async with http.get(url) as resp:
            check(resp.status == 401, f"session token invalid after stop ({resp.status})")

        # --- L2: remove the entry -> revoke only a token we created ------------
        from types import SimpleNamespace
        from custom_components.sendspin_sync import async_remove_entry
        legacy_ours = fake.add_token("admin", True, TOKEN_NAME)
        legacy_user = fake.add_token("admin", True, "my own token")
        await async_remove_entry(hass, SimpleNamespace(data={"url": MA_URL, "token": legacy_user}))
        check(legacy_user in fake.tokens, "legacy entry: a token with another name is kept")
        await async_remove_entry(hass, SimpleNamespace(data={"url": MA_URL, "token": legacy_ours}))
        check(legacy_ours not in fake.tokens, "legacy entry: our legacy-named token revoked")
        flagged_user = fake.add_token("admin", True, TOKEN_NAME)
        await async_remove_entry(hass, SimpleNamespace(data={"url": MA_URL, "token": flagged_user, "token_created": False}))
        check(flagged_user in fake.tokens, "token_created False: never revoked")
        # a login-created token on the real entry, then remove it
        f = await flows.async_init("sendspin_sync", context={"source": "reconfigure", "entry_id": entry.entry_id})
        f = await flows.async_configure(f["flow_id"], {"url": MA_URL})
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "login"})
        f = await flows.async_configure(f["flow_id"], {"ma_browser_url": MA_URL, "ha_url": HA_URL})
        f = await browser_login(hass, http, f, fake.add_token("admin", long_lived=False, name="login"))
        await hass.async_block_till_done()
        entry = hass.config_entries.async_entries("sendspin_sync")[0]
        created = entry.data["token"]
        check(entry.data.get("token_created") is True and created in fake.tokens, "login token on the entry")
        check(manual in fake.tokens, "replaced manual token kept (not ours)")
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        check(created not in fake.tokens, "entry removal revoked the created token")
    finally:
        await http.close()
        await hass.async_stop()
        await runner.cleanup()
        await asyncio.get_running_loop().run_in_executor(None, shutil.rmtree, tmp, True)
    print(f"{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
