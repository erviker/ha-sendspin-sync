from urllib.parse import parse_qs, urlparse

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from core.auth import (
    TOKEN_NAME,
    NotAdminError,
    callback_url,
    exchange_code,
    jwt_claims,
    login_url,
    redirect_category,
    server_info,
)
from core.ma_client import MaAuthError
from fake_ma import FakeMa, make_token


@pytest.fixture
async def ma():
    fake = FakeMa()
    server = TestServer(fake.app())
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        yield fake, session, str(server.make_url("")).rstrip("/")
    await server.close()


def test_login_url_carries_return_url_with_state():
    ret = callback_url("http://172.31.255.5:8123/", "abc/=")
    assert ret == "http://172.31.255.5:8123/api/sendspin_sync/auth/callback?state=abc%2F%3D"
    url = urlparse(login_url("http://172.31.255.5:8095/", ret))
    assert url.path == "/login"
    query = parse_qs(url.query)
    assert query["return_url"] == [ret]
    assert query["device_name"][0].startswith("Home Assistant")


def test_redirect_category_mirrors_music_assistant():
    cb = "/api/sendspin_sync/auth/callback?state=x"
    assert redirect_category("http://172.31.255.5:8123" + cb, None, None) == "trusted"
    assert redirect_category("http://localhost:8123" + cb, None, None) == "trusted"
    assert redirect_category("http://homeassistant.local/x", None, None) == "trusted"
    assert redirect_category("https://ha.example.com" + cb, None, None) == "external"
    assert redirect_category("https://ha.example.com" + cb, None, "https://ha.example.com") == "trusted"
    assert redirect_category("http://ha.example.com" + cb, None, "https://ha.example.com") == "external"
    assert redirect_category("http://ma.example:8095/cb", "http://ma.example:8095", None) == "trusted"


def test_jwt_claims_tolerates_garbage():
    assert jwt_claims(make_token("j1"))["jti"] == "j1"
    assert jwt_claims("not-a-jwt") == {}


async def test_server_info(ma):
    fake, session, url = ma
    assert (await server_info(session, url))["base_url"] == fake.info["base_url"]


async def test_exchange_short_lived_code_creates_long_lived_and_revokes(ma):
    fake, session, url = ma
    old = fake.add_token("admin", True, TOKEN_NAME)  # from an earlier setup
    code = fake.add_token("admin", long_lived=False, name="login")
    result = await exchange_code(session, url, code)
    claims = jwt_claims(result.token)
    assert claims["is_long_lived"] is True and claims["token_name"] == TOKEN_NAME
    assert code not in fake.tokens  # login session revoked
    assert old not in fake.tokens  # earlier integration token revoked
    assert result.token in fake.tokens
    assert result.warnings == []


async def test_exchange_keeps_long_lived_code(ma):
    fake, session, url = ma
    code = fake.add_token("admin", long_lived=True, name="something")
    result = await exchange_code(session, url, code)
    assert result.token == code
    assert not any(c == "auth/token/create" for c, _ in fake.calls)


async def test_exchange_rejects_non_admin(ma):
    fake, session, url = ma
    code = fake.add_token("user", long_lived=False)
    with pytest.raises(NotAdminError):
        await exchange_code(session, url, code)
    assert not any(c == "auth/token/create" for c, _ in fake.calls)
    assert code not in fake.tokens  # login session revoked on failure


async def test_exchange_rejects_unknown_code(ma):
    _, session, url = ma
    with pytest.raises(MaAuthError):
        await exchange_code(session, url, make_token("forged"))
