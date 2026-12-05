from core.model import (
    SendspinPlayer,
    build_groups,
    build_sendspin_players,
    delay_status,
    sendspin_target,
)
from fake_ma import default_players


def test_groups_and_members():
    groups = build_groups(default_players())
    assert [g.group_id for g in groups] == ["syncgroup_one", "syncgroup_two"]
    assert groups[0].members == ["up_kitchen", "up_office"]


def test_sendspin_players_resolve_protocol_ids_and_groups():
    players = default_players()
    result = build_sendspin_players(players, build_groups(players))
    assert set(result) == {"up_kitchen", "up_office", "up_laptop"}
    assert result["up_office"].target_id == "ss_office"
    assert result["up_office"].groups == ["syncgroup_one", "syncgroup_two"]
    assert "chromecast_1" not in result and "ss_kitchen" not in result


def test_native_sendspin_player_is_its_own_target():
    assert sendspin_target({"player_id": "abc", "provider": "sendspin--x"}) == "abc"
    assert sendspin_target({"player_id": "abc", "provider": "chromecast"}) is None


def test_delay_status():
    p = SendspinPlayer("a", "b", "n", True, None, None)
    assert delay_status(p) == "unsupported"
    p.available = False
    assert delay_status(p) == "offline"
    p.delay_supported = True
    assert delay_status(p) == "ok"


def test_unavailable_sendspin_output_is_flagged():
    players = default_players()
    office = next(p for p in players if p["player_id"] == "up_office")
    office["output_protocols"][1]["available"] = False
    result = build_sendspin_players(players, build_groups(players))
    assert result["up_office"].target_available is False
    assert result["up_kitchen"].target_available is True
