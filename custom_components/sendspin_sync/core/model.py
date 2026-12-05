"""Turn MA ``players/all`` output into sync groups and Sendspin players."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SENDSPIN_DOMAIN = "sendspin"


@dataclass
class SendspinPlayer:
    """A visible MA player that can output via Sendspin."""

    player_id: str  # the player users see (universal ``up…`` or native sendspin)
    target_id: str  # the Sendspin protocol player id that owns the delay config
    name: str
    available: bool
    volume_level: int | None
    volume_muted: bool | None
    delay_supported: bool = False
    delay_ms: int | None = None
    # "ok" | "unsupported" (client/MA has no static delay) | "offline" | "unknown"
    delay_status: str = "unknown"
    # False when MA lists the Sendspin output as unavailable (stale or offline)
    target_available: bool = True
    groups: list[str] = field(default_factory=list)


@dataclass
class SyncGroup:
    group_id: str
    name: str
    members: list[str]
    playback_state: str | None
    available: bool


def is_sync_group(player: dict[str, Any]) -> bool:
    pid = str(player.get("player_id", ""))
    provider = str(player.get("provider", ""))
    return pid.startswith("syncgroup_") or provider.startswith("sync_group")


def sendspin_target(player: dict[str, Any]) -> str | None:
    """Return the Sendspin protocol player id behind a player, if any."""
    provider = str(player.get("provider", ""))
    if provider.startswith(SENDSPIN_DOMAIN):
        return str(player["player_id"])
    for proto in player.get("output_protocols") or []:
        if proto.get("protocol_domain") == SENDSPIN_DOMAIN and proto.get("output_protocol_id"):
            if proto["output_protocol_id"] in ("native",):
                return str(player["player_id"])
            return str(proto["output_protocol_id"])
    return None


def _visible(player: dict[str, Any]) -> bool:
    return player.get("type") != "protocol" and player.get("enabled", True) is not False


def build_groups(players: list[dict[str, Any]]) -> list[SyncGroup]:
    groups = []
    for player in players:
        if not is_sync_group(player) or not _visible(player):
            continue
        members = list(player.get("static_group_members") or player.get("group_members") or [])
        groups.append(
            SyncGroup(
                group_id=str(player["player_id"]),
                name=str(player.get("name") or player["player_id"]),
                members=members,
                playback_state=player.get("playback_state"),
                available=bool(player.get("available", False)),
            )
        )
    groups.sort(key=lambda g: g.name.lower())
    return groups


def build_sendspin_players(
    players: list[dict[str, Any]], groups: list[SyncGroup]
) -> dict[str, SendspinPlayer]:
    """Map player_id -> SendspinPlayer for every visible Sendspin-capable player."""
    result: dict[str, SendspinPlayer] = {}
    for player in players:
        if is_sync_group(player) or not _visible(player):
            continue
        target = sendspin_target(player)
        if target is None:
            continue
        pid = str(player["player_id"])
        proto = next(
            (o for o in player.get("output_protocols") or [] if o.get("output_protocol_id") == target),
            None,
        )
        result[pid] = SendspinPlayer(
            player_id=pid,
            target_id=target,
            name=str(player.get("name") or pid),
            available=bool(player.get("available", False)),
            volume_level=player.get("volume_level"),
            volume_muted=player.get("volume_muted"),
            target_available=bool(proto.get("available", True)) if proto else True,
        )
    for group in groups:
        for member in group.members:
            if member in result:
                result[member].groups.append(group.group_id)
    return result


def player_index(players: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(p.get("player_id")): p for p in players}


def delay_status(player: SendspinPlayer) -> str:
    """Classify why a delay is (not) adjustable.

    MA only exposes ``sendspin_static_delay`` while the Sendspin client is
    connected and announces output-delay support, and MA versions before the
    setting existed never expose it.
    """
    if player.delay_supported:
        return "ok"
    if not player.available:
        return "offline"
    return "unsupported"
