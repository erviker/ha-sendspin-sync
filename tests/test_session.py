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


# --- M2: large (paged) queues are restored exactly or left alone -----------

BIG = [f"lib://t{i}" for i in range(1200)]


def queue_names(fake):
    return [i["name"] for i in fake.queues["syncgroup_one"]["items"]]


async def test_large_playing_queue_is_restored_exactly(env):
    fake, mgr = env
    items = fake.add_queue("syncgroup_one", BIG, current=10, state="playing", elapsed=42)
    ids = [i["queue_item_id"] for i in items]
    await mgr.start("syncgroup_one", "chirp", 20)
    report = await mgr.stop()
    q = fake.queues["syncgroup_one"]
    assert [i["queue_item_id"] for i in q["items"]] == ids  # same items, same ids
    assert q["state"] == "playing" and q["current_index"] == 10 and q["elapsed_time"] == 42
    assert report["warnings"] == []
    assert not any(c == "player_queues/clear" for c, _ in fake.calls)


async def test_large_queue_rebuilt_exactly_when_ma_ignores_delete(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", BIG, current=3, state="idle")
    fake.ignore_delete = True
    await mgr.start("syncgroup_one", "chirp", 20)
    report = await mgr.stop()
    assert queue_names(fake) == BIG
    assert report["warnings"] == []


async def test_large_ended_queue_is_rebuilt_exactly(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", BIG, current=1199, state="idle", ended=True)
    await mgr.start("syncgroup_one", "chirp", 20)
    assert len(fake.queues["syncgroup_one"]["items"]) == 1  # MA cleared it for the signal
    report = await mgr.stop()
    assert queue_names(fake) == BIG
    assert any("rebuilt" in w for w in report["warnings"])


async def test_queue_over_the_cap_is_never_cleared(env):
    fake, mgr = env
    mgr._queue_max = 1000
    items = fake.add_queue("syncgroup_one", BIG, current=5, state="playing", elapsed=7)
    ids = [i["queue_item_id"] for i in items]
    await mgr.start("syncgroup_one", "chirp", 20)
    assert mgr.session.signal_item_ids  # remembered by id, no listing needed
    report = await mgr.stop()
    q = fake.queues["syncgroup_one"]
    assert [i["queue_item_id"] for i in q["items"]] == ids
    assert q["current_index"] == 5 and q["state"] == "playing"
    assert report["warnings"] == []
    assert not any(c == "player_queues/clear" for c, _ in fake.calls)
    assert all(a.get("offset", 0) < 1000 for c, a in fake.calls if c == "player_queues/items")


async def test_queue_over_the_cap_with_stuck_signal_is_left_alone(env):
    fake, mgr = env
    mgr._queue_max = 1000
    fake.add_queue("syncgroup_one", BIG, current=5, state="idle")
    fake.ignore_delete = True
    await mgr.start("syncgroup_one", "chirp", 20)
    report = await mgr.stop()
    names = queue_names(fake)
    assert [n for n in names if SIGNAL_PATH not in n] == BIG  # nothing lost
    assert any("still in the group queue" in w for w in report["warnings"])
    assert not any(c == "player_queues/clear" for c, _ in fake.calls)


async def test_ended_queue_that_cannot_be_rebuilt_is_not_touched(env):
    fake, mgr = env
    mgr._queue_max = 1000
    fake.add_queue("syncgroup_one", BIG, current=1199, state="idle", ended=True)
    with pytest.raises(SessionError):
        await mgr.start("syncgroup_one", "chirp", 20)
    assert queue_names(fake) == BIG
    assert mgr.session is None
    assert not any(c == "player_queues/play_media" for c, _ in fake.calls)


async def test_ended_queue_with_items_without_uri_is_not_touched(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=1, state="idle", ended=True)
    fake.queues["syncgroup_one"]["items"][0]["media_item"] = {}  # e.g. a radio stream item
    with pytest.raises(SessionError):
        await mgr.start("syncgroup_one", "chirp", 20)
    assert len(fake.queues["syncgroup_one"]["items"]) == 2


async def test_user_edits_during_the_session_are_kept(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="idle")
    fake.ignore_delete = True
    await mgr.start("syncgroup_one", "chirp", 20)
    fake.queues["syncgroup_one"]["items"].append(fake._item("lib://added-by-user"))
    report = await mgr.stop()
    names = queue_names(fake)
    assert "lib://added-by-user" in names and names[0] == "lib://a"
    assert not any(c == "player_queues/clear" for c, _ in fake.calls)
    assert report["warnings"]


async def test_queue_emptied_by_the_user_is_not_rebuilt(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a", "lib://b"], current=0, state="playing")
    await mgr.start("syncgroup_one", "chirp", 20)
    # someone removes everything but the (playing) test signal during the session
    q = fake.queues["syncgroup_one"]
    q["items"] = [i for i in q["items"] if SIGNAL_PATH in i["name"]]
    q["current_index"] = 0
    report = await mgr.stop()
    assert not any(SIGNAL_PATH not in n for n in queue_names(fake))  # nothing came back
    assert not any(c == "player_queues/play_media" and a["option"] == "add" for c, a in fake.calls)
    assert report["warnings"]


async def test_only_this_sessions_signal_is_removed(env):
    fake, mgr = env
    fake.add_queue("syncgroup_one", ["lib://a"], current=0, state="playing")
    stale = fake._item(f"{BASE}{SIGNAL_PATH}noise.wav?s=old-session")
    fake.queues["syncgroup_one"]["items"].append(stale)
    await mgr.start("syncgroup_one", "chirp", 20)
    await mgr.stop()
    ids = [i["queue_item_id"] for i in fake.queues["syncgroup_one"]["items"]]
    assert stale["queue_item_id"] in ids  # not ours, not deleted
    deleted = [a["item_id_or_index"] for c, a in fake.calls if c == "player_queues/delete_item"]
    assert stale["queue_item_id"] not in deleted


# --- M4: only the starter keeps the session alive ----------------------------


async def test_session_is_kept_alive_only_with_its_keepalive_token(env):
    fake, mgr = env
    session = await mgr.start("syncgroup_one", None, 5)
    session.last_activity = 0.0
    assert mgr.keepalive("wrong") is False
    assert mgr.keepalive("") is False
    assert session.last_activity == 0.0
    assert mgr.keepalive(session.keepalive_token) is True
    assert session.last_activity > 0
    assert "keepalive_token" not in session.as_dict() and "signal_token" not in session.as_dict()
    assert session.keepalive_token not in str(session.as_dict())
    await mgr.stop()
    assert mgr.keepalive(session.keepalive_token) is False


async def test_idle_session_expires_without_keepalive(env):
    fake, mgr = env
    mgr._timeout_s = 0.2
    await mgr.start("syncgroup_one", None, 5)
    # what a passive card does: read the state, never touch
    for _ in range(5):
        _ = mgr.session and mgr.session.as_dict()
        await asyncio.sleep(0.1)
    assert mgr.session is None


# --- L3: per-session signal token ------------------------------------------


async def test_signal_token_is_random_and_checked(env):
    fake, mgr = env
    assert mgr.signal_allowed("chirp", "x") is False
    session = await mgr.start("syncgroup_one", "chirp", 20)
    play = [a for c, a in fake.calls if c == "player_queues/play_media"][0]
    assert play["media"].endswith(f"?s={session.signal_token}") and len(session.signal_token) >= 16
    assert mgr.signal_allowed("chirp", session.signal_token)
    assert not mgr.signal_allowed("noise", session.signal_token)
    assert not mgr.signal_allowed("chirp", session.signal_token[:-1])
    assert not mgr.signal_allowed("chirp", None)
    await mgr.stop()
    assert not mgr.signal_allowed("chirp", session.signal_token)


async def test_signal_is_prepared_before_anything_changes(env):
    fake, mgr = env
    order = []

    async def prepare(name):
        order.append(("prepare", name, len(fake.calls)))

    mgr._prepare_signal = prepare
    await mgr.start("syncgroup_one", "musical", 20)
    assert order and order[0][1] == "musical"
    before = [c for c, _ in fake.calls[: order[0][2]]]
    assert not any(c.startswith("players/cmd") or c == "player_queues/play_media" for c in before)
    await mgr.stop()

    async def broken(name):
        raise OSError("disk full")

    mgr._prepare_signal = broken
    fake.calls.clear()
    with pytest.raises(SessionError):
        await mgr.start("syncgroup_one", "musical", 20)
    assert not any(c.startswith("players/cmd") for c, _ in fake.calls)
