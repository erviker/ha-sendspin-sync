import asyncio

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from core.ma_client import MaClient
from core.session import SIGNAL_PATH, SessionError, SessionManager
from fake_ma import TOKEN, FakeMa

BASE = "http://ha.invalid:8123"


@pytest.fixture
async def env():
    fake = FakeMa()
    server = TestServer(fake.app())
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        client = MaClient(session, str(server.make_url("")), TOKEN)
        yield fake, SessionManager(client, BASE, command_gap_s=0, restore_settle_s=0)
    await server.close()


def volumes(fake):
    return {p: (fake.player(p)["volume_level"], fake.player(p)["volume_muted"]) for p in ("up_kitchen", "up_office")}


async def test_start_plays_signal_into_group_queue_and_sets_test_volume(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="idle")
    await mgr.start("syncgroup_one", "chirp", 25)
    play = [a for c, a in fake.calls if c == "player_queues/play_media"][0]
    assert play["option"] == "play"
    assert play["media"].startswith(f"{BASE}{SIGNAL_PATH}chirp.wav?s=")
    assert volumes(fake) == {"up_kitchen": (25, False), "up_office": (25, False)}
    assert [i["name"] for i in fake.queues["syncgroup_one"]["items"]][0:2] == ["lib://a", play["media"]]


async def test_solo_uses_volume_not_mute(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", "chirp", 30)
    fake.calls.clear()
    await mgr.solo("syncgroup_one", "up_kitchen")
    assert fake.player("up_kitchen")["volume_level"] == 30
    assert fake.player("up_office")["volume_level"] == 0
    assert fake.player("up_office")["volume_muted"] is False  # never muted for solo
    assert not any(c == "players/cmd/volume_mute" and a["muted"] for c, a in fake.calls)
    await mgr.solo("syncgroup_one", "up_office")
    assert fake.player("up_office")["volume_level"] == 30
    assert fake.player("up_kitchen")["volume_level"] == 0
    await mgr.solo("syncgroup_one", None)
    assert fake.player("up_kitchen")["volume_level"] == 30
    with pytest.raises(SessionError):
        await mgr.solo("syncgroup_one", "up_laptop")


async def test_solo_falls_back_to_mute_without_volume_control(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", None, 30)
    fake.fail_for = {("players/cmd/volume_set", "up_office")}
    await mgr.solo("syncgroup_one", "up_kitchen")
    assert fake.player("up_office")["volume_muted"] is True


async def test_stop_restores_volume_mute_and_playing_queue(env):
    fake, mgr = env
    items = fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=1, state="playing", elapsed=42.7)
    fake.queues["syncgroup_one"]["repeat_mode"] = "all"
    original_ids = [i["queue_item_id"] for i in items]
    before = volumes(fake)
    await mgr.start("syncgroup_one", "chirp", 30)
    await mgr.solo("syncgroup_one", "up_kitchen")
    report = await mgr.stop()
    assert report["restored"] and report["warnings"] == []
    assert volumes(fake) == before
    q = fake.queues["syncgroup_one"]
    assert [i["queue_item_id"] for i in q["items"]] == original_ids
    assert q["state"] == "playing" and q["items"][q["current_index"]]["name"] == "lib://b"
    assert q["elapsed_time"] == 42
    assert q["repeat_mode"] == "all"
    assert ("player_queues/repeat", {"queue_id": "syncgroup_one", "repeat_mode": "one"}) in fake.calls
    assert mgr.session is None
    assert (await mgr.stop())["restored"] is False  # idempotent


async def test_stop_rebuilds_queue_that_ma_cleared(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=1, state="idle", ended=True)
    await mgr.start("syncgroup_one", "chirp", 30)
    report = await mgr.stop()
    names = [i["name"] for i in fake.queues["syncgroup_one"]["items"]]
    assert names == ["lib://a", "lib://b"]
    assert any("rebuilt" in w for w in report["warnings"])


async def test_empty_queue_is_cleared_after(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", "clicks", None)
    await mgr.stop("syncgroup_one")
    assert fake.queues["syncgroup_one"]["items"] == []


async def test_signal_none_leaves_queue_alone(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a"], current=0, state="playing")
    await mgr.start("syncgroup_one", None, 30)
    await mgr.stop()
    assert not any(c.startswith("player_queues/") and c != "player_queues/get" for c, _ in fake.calls)
    assert fake.queues["syncgroup_one"]["state"] == "playing"


async def test_one_session_at_a_time(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", None, None)
    assert (await mgr.start("syncgroup_one", None, None)).group_id == "syncgroup_one"
    with pytest.raises(SessionError):
        await mgr.start("syncgroup_two", None, None)
    with pytest.raises(SessionError):
        await mgr.stop("syncgroup_two")


async def test_unknown_group(env):
    _, mgr = env
    with pytest.raises(SessionError):
        await mgr.start("syncgroup_nope", None, None)


async def test_idle_session_auto_restores(env):
    fake, mgr = env
    mgr._timeout_s = 0.2
    before = volumes(fake)
    await mgr.start("syncgroup_one", None, 5)
    await asyncio.sleep(0.5)
    assert mgr.session is None
    assert volumes(fake) == before


async def test_restore_rebuilds_when_ma_ignores_delete(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="idle")
    fake.ignore_delete = True  # MA ignores deletes of items still in the buffer
    await mgr.start("syncgroup_one", "chirp", 30)
    report = await mgr.stop()
    assert [i["name"] for i in fake.queues["syncgroup_one"]["items"]] == ["lib://a", "lib://b"]
    assert report["warnings"] == []


async def test_volume_is_sent_after_mute(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", None, 25)
    order = [(c, a["player_id"]) for c, a in fake.calls if c.startswith("players/cmd/volume")]
    kitchen = [c for c, pid in order if pid == "up_kitchen"]
    assert kitchen[-1] == "players/cmd/volume_set"
    fake.calls.clear()
    await mgr.stop()
    kitchen = [c for c, a in fake.calls if c.startswith("players/cmd/volume") and a["player_id"] == "up_kitchen"]
    assert kitchen[0] == "players/cmd/volume_mute" and kitchen[-1] == "players/cmd/volume_set"


async def test_snapshot_prefers_protocol_player_state(env):
    fake, mgr = env
    # universal player shows a stale "muted 77", the Sendspin player the truth
    fake.player("up_kitchen").update(volume_level=77, volume_muted=True)
    fake.players.append(
        {"player_id": "ss_office", "provider": "sendspin", "type": "protocol", "name": "x",
         "volume_level": 42, "volume_muted": False}
    )
    fake.player("ss_kitchen").update(volume_level=42, volume_muted=False)
    session = await mgr.start("syncgroup_one", None, 25)
    assert session.volumes["up_kitchen"] == (42, False)
    assert session.volumes["up_office"] == (42, False)
    await mgr.stop()
    assert fake.player("up_kitchen")["volume_level"] == 42
    assert fake.player("up_kitchen")["volume_muted"] is False


async def test_start_with_solo_silences_others_before_the_signal(env):
    fake, mgr = env
    await mgr.start("syncgroup_one", "noise", 30, solo="up_office")
    play_at = next(i for i, (c, _) in enumerate(fake.calls) if c == "player_queues/play_media")
    kitchen_zero = next(
        i for i, (c, a) in enumerate(fake.calls)
        if c == "players/cmd/volume_set" and a["player_id"] == "up_kitchen" and a["volume_level"] == 0
    )
    assert kitchen_zero < play_at
    assert fake.player("up_office")["volume_level"] == 30
    assert mgr.session.solo == "up_office"
    await mgr.stop()


async def test_noise_session_has_short_idle_timeout(env):
    _, mgr = env
    session = await mgr.start("syncgroup_one", "noise", 30)
    assert mgr._session_timeout(session) <= 180
    await mgr.stop()
    session = await mgr.start("syncgroup_one", "clicks", 30)
    assert mgr._session_timeout(session) == mgr._timeout_s
    await mgr.stop()
