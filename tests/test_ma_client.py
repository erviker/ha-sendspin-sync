import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from core.ma_client import (
    MaAuthError,
    MaClient,
    MaCommandError,
    MaConnectionError,
    clamp_delay,
)
from fake_ma import TOKEN, FakeMa


@pytest.fixture
async def ma():
    fake = FakeMa()
    server = TestServer(fake.app())
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        yield fake, MaClient(session, str(server.make_url("")), TOKEN), session, server
    await server.close()


async def test_sends_bearer_token_and_parses_result(ma):
    fake, client, _, _ = ma
    players = await client.players()
    assert any(p["player_id"] == "syncgroup_one" for p in players)
    assert fake.auth_headers[-1] == f"Bearer {TOKEN}"


async def test_bad_token_raises_auth_error(ma):
    _, _, session, server = ma
    bad = MaClient(session, str(server.make_url("")), "wrong")
    with pytest.raises(MaAuthError):
        await bad.players()


async def test_command_error(ma):
    fake, client, _, _ = ma
    fake.fail["players/all"] = 500
    with pytest.raises(MaCommandError) as err:
        await client.players()
    assert err.value.status == 500


async def test_connection_error():
    async with aiohttp.ClientSession() as session:
        client = MaClient(session, "http://127.0.0.1:9", TOKEN, timeout=2)
        with pytest.raises(MaConnectionError):
            await client.players()


async def test_get_delay_supported_unsupported_and_unknown(ma):
    fake, client, _, _ = ma
    assert await client.get_delay("ss_office") == (True, 200)
    assert await client.get_delay("ss_laptop") == (False, None)
    with pytest.raises(MaCommandError):
        await client.get_delay("ss_missing")


async def test_set_delay_clamps_and_uses_protocol_player(ma):
    fake, client, _, _ = ma
    assert await client.set_delay("ss_kitchen", 12.6) == 13
    assert fake.calls[-1] == (
        "config/players/save",
        {"player_id": "ss_kitchen", "values": {"sendspin_static_delay": 13}},
    )
    assert await client.set_delay("ss_kitchen", 99999) == 5000
    assert await client.set_delay("ss_kitchen", -4) == 0


def test_clamp_delay():
    assert clamp_delay(4999.6) == 5000
    assert clamp_delay(-0.4) == 0


def test_repr_hides_token():
    client = MaClient(None, "http://x", "secret-token")  # type: ignore[arg-type]
    assert "secret" not in repr(client)


# --- M1: the token never leaks through redirects or error text -------------

SECRET = "SECRET-TOKEN-XYZ"


def _all_text(err: BaseException) -> str:
    import traceback

    return str(err) + repr(err) + "".join(traceback.format_exception(err))


@pytest.fixture
async def redirect_servers():
    """/api redirects to itself (loop) or to a second server (cross host)."""
    from aiohttp import web

    seen: list[str | None] = []

    async def sink(request):
        seen.append(request.headers.get("Authorization"))
        return web.json_response([])

    target = TestServer(_app(sink))
    await target.start_server()

    async def loop(request):
        raise web.HTTPFound("/api")

    async def cross(request):
        raise web.HTTPTemporaryRedirect(str(target.make_url("/api")))

    looping = TestServer(_app(loop))
    crossing = TestServer(_app(cross))
    await looping.start_server()
    await crossing.start_server()
    yield looping, crossing, seen
    for srv in (looping, crossing, target):
        await srv.close()


def _app(handler):
    from aiohttp import web

    app = web.Application()
    app.router.add_route("*", "/api", handler)
    app.router.add_route("*", "/info", handler)
    return app


async def test_redirect_loop_never_leaks_token(redirect_servers):
    from core.ma_client import MaRedirectError

    looping, crossing, seen = redirect_servers
    async with aiohttp.ClientSession() as session:
        for srv in (looping, crossing):
            client = MaClient(session, str(srv.make_url("")), SECRET)
            with pytest.raises(MaRedirectError) as err:
                await client.players()
            assert isinstance(err.value, MaCommandError)
            assert 300 <= err.value.status < 400
            assert SECRET not in _all_text(err.value)
            # the target's origin is reported, so the user can fix the URL
            assert err.value.location.startswith("http://127.0.0.1:")
            assert "/api" not in err.value.location
    assert seen == []  # the redirect target never got the token


async def test_server_info_does_not_follow_redirects(redirect_servers):
    from core.auth import server_info

    from core.ma_client import MaRedirectError

    looping, crossing, seen = redirect_servers
    async with aiohttp.ClientSession() as session:
        for srv in (looping, crossing):
            with pytest.raises(MaRedirectError):
                await server_info(session, str(srv.make_url("")))
    assert seen == []


async def test_connection_error_text_has_no_details():
    async with aiohttp.ClientSession() as session:
        client = MaClient(session, "http://127.0.0.1:9", SECRET, timeout=2)
        with pytest.raises(MaConnectionError) as err:
            await client.players()
    assert SECRET not in _all_text(err.value)
    assert err.value.__cause__ is None


async def test_error_body_echoing_the_token_is_redacted():
    from aiohttp import web

    async def echo(request):
        return web.Response(status=500, text="proxy saw " + request.headers["Authorization"])

    server = TestServer(_app(echo))
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        client = MaClient(session, str(server.make_url("")), SECRET)
        with pytest.raises(MaCommandError) as err:
            await client.players()
    await server.close()
    assert SECRET not in _all_text(err.value)


async def test_queue_items_all_pages_until_exhausted(ma):
    from core.ma_client import QueueTooLargeError

    fake, client, _, _ = ma
    fake.add_queue("q", [f"lib://t{i}" for i in range(1200)], current=0, state="idle")
    items = await client.queue_items_all("q", 2000)
    assert [i["name"] for i in items] == [f"lib://t{i}" for i in range(1200)]
    offsets = [a["offset"] for c, a in fake.calls if c == "player_queues/items"]
    assert offsets == [0, 500, 1000]
    with pytest.raises(QueueTooLargeError):
        await client.queue_items_all("q", 1000)
