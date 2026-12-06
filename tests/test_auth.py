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
    revoke_login_code,
    revoke_own_token,
    server_info,
    token_name,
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
    result = await exchange_code(session, url, code, previous_token_id=jwt_claims(old)["jti"])
    claims = jwt_claims(result.token)
    assert claims["is_long_lived"] is True and claims["token_name"] == TOKEN_NAME
    assert code not in fake.tokens  # login session revoked
    assert old not in fake.tokens  # earlier integration token revoked
    assert result.token in fake.tokens
    assert result.warnings == []
    assert result.created is True


async def test_exchange_keeps_long_lived_code(ma):
    fake, session, url = ma
    code = fake.add_token("admin", long_lived=True, name="something")
    result = await exchange_code(session, url, code)
    assert result.token == code
    assert result.created is False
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


# --- L5: per-instance token name, cleanup limited to our own tokens -------------


def test_token_name_is_per_instance():
    a = token_name("0123456789abcdef0123456789abcdef")
    assert a.startswith(TOKEN_NAME) and "01234567" in a and a != TOKEN_NAME
    assert a != token_name("fedcba9876543210fedcba9876543210")


async def test_cleanup_only_revokes_this_instances_tokens(ma):
    fake, session, url = ma
    mine = token_name("aaaaaaaa-instance")
    theirs = token_name("bbbbbbbb-instance")
    own_old = fake.add_token("admin", True, mine)
    other_ha = fake.add_token("admin", True, theirs)
    legacy_other = fake.add_token("admin", True, TOKEN_NAME)  # another HA, old version
    legacy_mine = fake.add_token("admin", True, TOKEN_NAME)  # this entry's token from 0.3.2
    code = fake.add_token("admin", long_lived=False, name="login")
    result = await exchange_code(
        session, url, code, name=mine, previous_token_id=jwt_claims(legacy_mine)["jti"]
    )
    assert jwt_claims(result.token)["token_name"] == mine
    assert own_old not in fake.tokens and legacy_mine not in fake.tokens
    assert other_ha in fake.tokens and legacy_other in fake.tokens
    assert result.token in fake.tokens


async def test_service_role_is_accepted(ma):
    fake, session, url = ma
    code = fake.add_token("service", long_lived=False)
    result = await exchange_code(session, url, code)
    assert result.token in fake.tokens


# --- L2: revoke on remove, only what we created ----------------------------------


async def test_revoke_own_token(ma):
    fake, session, url = ma
    created = fake.add_token("admin", True, token_name("aaaaaaaa"))
    assert await revoke_own_token(session, url, created, True) is True
    assert created not in fake.tokens
    users = fake.add_token("admin", True, "my personal token")
    assert await revoke_own_token(session, url, users, False) is False
    assert users in fake.tokens
    # entries from 0.3.2 have no flag: only a token under our name is revoked
    assert await revoke_own_token(session, url, users, None, (TOKEN_NAME,)) is False
    assert users in fake.tokens
    legacy = fake.add_token("admin", True, TOKEN_NAME)
    assert await revoke_own_token(session, url, legacy, None, (TOKEN_NAME,)) is True
    assert legacy not in fake.tokens
    # MA unreachable or token already gone: no exception
    assert await revoke_own_token(session, url, legacy, True) is False
    assert await revoke_own_token(session, "http://127.0.0.1:9", created, True) is False


# --- L4: an orphaned login code is revoked with itself ----------------------------


async def test_revoke_login_code(ma):
    fake, session, url = ma
    code = fake.add_token("admin", long_lived=False, name="login")
    assert await revoke_login_code(session, url, code) is True
    assert code not in fake.tokens
    long_lived = fake.add_token("admin", True, "keep me")
    assert await revoke_login_code(session, url, long_lived) is False
    assert long_lived in fake.tokens
    assert await revoke_login_code(session, url, "garbage") is False


# --- M3: plain http only flagged when it crosses a network ------------------------


def test_insecure_url():
    from core.auth import insecure_url

    assert insecure_url("http://192.168.1.20:8095")
    assert insecure_url("http://music.lan:8095")
    assert insecure_url("http://ma.example.com")
    assert not insecure_url("https://192.168.1.20:8095")
    assert not insecure_url("http://localhost:8095")
    assert not insecure_url("http://127.0.0.1:8095")
    assert not insecure_url("http://[::1]:8095")
    assert not insecure_url("http://d5369777-music-assistant:8095")  # the add-on
    assert not insecure_url("http://local-music-assistant:8095")
    assert not insecure_url("http://172.30.33.5:8095")  # Supervisor network
