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
