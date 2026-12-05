"""In-memory fake of the Music Assistant JSON-RPC API used by the tests."""

from __future__ import annotations

import copy
import itertools
from typing import Any

from aiohttp import web

TOKEN = "test-token"


def default_players() -> list[dict[str, Any]]:
    return [
        {
            "player_id": "syncgroup_one",
            "provider": "sync_group",
            "type": "group",
            "name": "Upstairs",
            "available": True,
            "static_group_members": ["up_kitchen", "up_office"],
            "group_members": ["up_kitchen", "up_office"],
            "playback_state": "idle",
        },
        {
            "player_id": "syncgroup_two",
            "provider": "sync_group",
            "type": "group",
            "name": "Whole house",
            "available": True,
            "static_group_members": ["up_office", "up_laptop"],
            "playback_state": "idle",
        },
        {
            "player_id": "up_kitchen",
            "provider": "universal_player",
            "type": "player",
            "name": "Kitchen",
            "available": True,
            "volume_level": 55,
            "volume_muted": False,
            "output_protocols": [
                {"output_protocol_id": "ss_kitchen", "protocol_domain": "sendspin", "available": True}
            ],
        },
        {
            "player_id": "up_office",
            "provider": "universal_player",
            "type": "player",
            "name": "Office",
            "available": True,
            "volume_level": 20,
            "volume_muted": True,
            "output_protocols": [
                {"output_protocol_id": "ap_office", "protocol_domain": "airplay", "available": True},
                {"output_protocol_id": "ss_office", "protocol_domain": "sendspin", "available": True},
            ],
        },
        {
            "player_id": "up_laptop",
            "provider": "universal_player",
            "type": "player",
            "name": "Laptop",
            "available": True,
            "volume_level": 40,
            "volume_muted": False,
            "output_protocols": [
                {"output_protocol_id": "ss_laptop", "protocol_domain": "sendspin", "available": True}
            ],
        },
        {"player_id": "ss_kitchen", "provider": "sendspin", "type": "protocol", "name": "x"},
        {
            "player_id": "chromecast_1",
            "provider": "chromecast",
            "type": "player",
            "name": "TV",
            "available": True,
        },
    ]


class FakeMa:
    def __init__(self) -> None:
        self.players = default_players()
        # ss_laptop: connected client without delay support
        self.delays: dict[str, int | None] = {"ss_kitchen": 0, "ss_office": 200, "ss_laptop": None}
        self.queues: dict[str, dict[str, Any]] = {}
        self.no_mute: set[str] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.auth_headers: list[str | None] = []
        self.fail: dict[str, int] = {}
        self.ignore_delete = False
        self._ids = itertools.count(1)

    def player(self, pid: str) -> dict[str, Any]:
        return next(p for p in self.players if p["player_id"] == pid)

    def add_queue(self, qid: str, uris: list[str], current: int | None, state: str, elapsed=0.0, ended=False):
        items = [self._item(u) for u in uris]
        self.queues[qid] = {
            "items": items,
            "current_index": current,
            "state": state,
            "elapsed_time": elapsed,
            "ended": ended,
        }
        return items

    def _item(self, uri: str) -> dict[str, Any]:
        return {"queue_item_id": f"qi{next(self._ids)}", "name": uri, "media_item": {"uri": uri}}

    def queue_view(self, qid: str) -> dict[str, Any] | None:
        q = self.queues.get(qid)
        if q is None:
            return None
        cur = q["current_index"]
        return {
            "queue_id": qid,
            "state": q["state"],
            "current_index": cur,
            "current_item": copy.deepcopy(q["items"][cur]) if cur is not None and cur < len(q["items"]) else None,
            "elapsed_time": q["elapsed_time"],
            "ended": q["ended"],
            "repeat_mode": q.get("repeat_mode", "off"),
            "items": len(q["items"]),
        }

    # --- dispatch ---------------------------------------------------------

    def handle(self, command: str, a: dict[str, Any]) -> Any:
        self.calls.append((command, a))
        if command == "players/all":
            return copy.deepcopy(self.players)
        if command == "config/players/get_entries":
            pid = a["player_id"]
            if pid not in self.delays:
                raise KeyError(pid)
            entries = [{"key": "enabled", "value": True}]
            if self.delays[pid] is not None:
                entries.append({"key": "sendspin_static_delay", "value": self.delays[pid], "default_value": 0})
            return entries
        if command == "config/players/save":
            self.delays[a["player_id"]] = a["values"]["sendspin_static_delay"]
            return {}
        if command == "players/cmd/volume_set":
            self.player(a["player_id"])["volume_level"] = a["volume_level"]
            return None
        if command == "players/cmd/volume_mute":
            if a["player_id"] in self.no_mute:
                raise RuntimeError("mute not supported")
            self.player(a["player_id"])["volume_muted"] = a["muted"]
            return None
        if command == "player_queues/get":
            return self.queue_view(a["queue_id"])
        if command == "player_queues/items":
            return copy.deepcopy(self.queues.get(a["queue_id"], {"items": []})["items"])
        if command == "player_queues/get_active_queue":
            return None
        if command == "player_queues/play_media":
            q = self.queues.setdefault(
                a["queue_id"],
                {"items": [], "current_index": None, "state": "idle", "elapsed_time": 0, "ended": False},
            )
            media = a["media"] if isinstance(a["media"], list) else [a["media"]]
            new = [self._item(m) for m in media]
            if a["option"] == "play":
                if q["ended"]:
                    q["items"], q["current_index"], q["ended"] = [], None, False
                at = 0 if q["current_index"] is None else q["current_index"] + 1
                q["items"][at:at] = new
                q["current_index"], q["state"], q["elapsed_time"] = at, "playing", 0
            elif a["option"] == "add":
                q["items"].extend(new)
            return None
        if command == "player_queues/stop":
            self.queues[a["queue_id"]]["state"] = "idle"
            return None
        if command == "player_queues/repeat":
            self.queues[a["queue_id"]]["repeat_mode"] = a["repeat_mode"]
            return None
        if command == "player_queues/delete_item":
            if self.ignore_delete:
                return None
            q = self.queues[a["queue_id"]]
            q["items"] = [i for i in q["items"] if i["queue_item_id"] != a["item_id_or_index"]]
            return None
        if command == "player_queues/play_index":
            q = self.queues[a["queue_id"]]
            idx = next(i for i, it in enumerate(q["items"]) if it["queue_item_id"] == a["index"])
            q["current_index"], q["state"], q["elapsed_time"] = idx, "playing", a["seek_position"]
            return None
        if command == "player_queues/clear":
            q = self.queues[a["queue_id"]]
            q["items"], q["current_index"], q["state"] = [], None, "idle"
            return None
        if command == "player_queues/resume":
            return None
        raise LookupError(command)

    def app(self) -> web.Application:
        async def api(request: web.Request) -> web.Response:
            self.auth_headers.append(request.headers.get("Authorization"))
            if request.headers.get("Authorization") != f"Bearer {TOKEN}":
                return web.Response(status=401, text="Authentication required")
            body = await request.json()
            command = body["command"]
            if command in self.fail:
                return web.Response(status=self.fail[command], text="boom")
            try:
                result = self.handle(command, body.get("args") or {})
            except LookupError:
                return web.Response(status=400, text=f"Invalid Command: {command}")
            except Exception:  # MA hides details behind a bare 500
                return web.Response(status=500, text="Internal server error")
            return web.json_response(result)

        app = web.Application()
        app.router.add_post("/api", api)
        return app
