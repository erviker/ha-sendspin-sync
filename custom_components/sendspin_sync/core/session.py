"""Calibration session: snapshot a sync group, play a test signal, solo members,
and restore everything afterwards.

Restore limits (MA 2.10 queue semantics):
- ``play`` inserts the signal after the current item; on a queue that had
  already *ended* MA clears it first. We keep the item URIs and rebuild the
  queue with ``add`` in that case (position within the track is lost).
- A queue that was *paused* comes back stopped on the same item.
- Members that were playing from another queue get that queue resumed.
- The signal is played with repeat "one" so the group never falls through to
  the next queue item at test volume; the previous repeat mode is restored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .ma_client import MaClient, MaCommandError, MaError
from .model import build_groups, player_index, sendspin_target

_LOGGER = logging.getLogger(__name__)

SIGNAL_PATH = "/api/sendspin_sync/signal/"
DEFAULT_TIMEOUT_S = 20 * 60
# the calibration noise is unpleasant: stop it soon when the card goes away
NOISE_TIMEOUT_S = 3 * 60
# Some Sendspin clients (7.x with PipeWire) apply volume and mute with a
# read-modify-write of the sink; two commands milliseconds apart race and the
# older volume wins. Space them out and always send the volume last.
COMMAND_GAP_S = 0.3
RESTORE_SETTLE_S = 0.8


class SessionError(Exception):
    """User facing session error."""


@dataclass
class QueueSnapshot:
    queue_id: str
    state: str | None
    current_item_id: str | None
    elapsed: float
    item_ids: list[str]
    uris: list[str]
    repeat_mode: str | None = None


@dataclass
class Session:
    group_id: str
    group_name: str
    members: list[str]
    signal: str | None
    volume: int | None
    volumes: dict[str, tuple[int | None, bool | None]]
    queue: QueueSnapshot | None
    other_queues: list[str]
    marker: str | None = None
    solo: str | None = None
    muted_by_volume: set[str] = field(default_factory=set)
    started_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "group_name": self.group_name,
            "members": self.members,
            "signal": self.signal,
            "volume": self.volume,
            "solo": self.solo,
            "started_at": self.started_at,
        }


def _item_id(item: dict[str, Any]) -> str | None:
    value = item.get("queue_item_id")
    return str(value) if value is not None else None


def _item_uri(item: dict[str, Any]) -> str | None:
    if item.get("uri"):
        return str(item["uri"])
    media = item.get("media_item") or {}
    return str(media["uri"]) if media.get("uri") else None


def _volume_state(member: str, index: dict[str, dict[str, Any]]) -> tuple[int | None, bool | None]:
    """Volume and mute to restore for a member.

    Read them from the Sendspin protocol player when MA lists it: the client
    reports to that player directly, while the wrapping universal player's
    cached state can lag once its output protocol was cleared (seen after a
    stopped session: unmuted on the device, still muted in MA).
    """
    player = index[member]
    target = sendspin_target(player)
    proto = index.get(target) if target and target != member else None
    for source in (proto, player):
        if source and source.get("volume_level") is not None:
            return source.get("volume_level"), source.get("volume_muted")
    return player.get("volume_level"), player.get("volume_muted")


def _is_signal_item(item: dict[str, Any]) -> bool:
    return SIGNAL_PATH in json.dumps(item, default=str)


class SessionManager:
    """One calibration session at a time (there is one MA)."""

    def __init__(
        self,
        client: MaClient,
        signal_base_url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        on_change: Callable[[], None] | None = None,
        command_gap_s: float = COMMAND_GAP_S,
        restore_settle_s: float = RESTORE_SETTLE_S,
    ) -> None:
        self._gap = command_gap_s
        self._settle = restore_settle_s
        self._client = client
        self._signal_base = signal_base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._on_change = on_change
        self._lock = asyncio.Lock()
        self._watchdog: asyncio.Task | None = None
        self.session: Session | None = None
        self.last_report: dict[str, Any] | None = None

    def signal_url(self, signal: str, marker: str) -> str:
        return f"{self._signal_base}{SIGNAL_PATH}{signal}.wav?s={marker}"

    def touch(self) -> None:
        if self.session:
            self.session.last_activity = time.time()

    def _changed(self) -> None:
        if self._on_change:
            self._on_change()

    # start -------------------------------------------------------------------

    async def start(
        self, group_id: str, signal: str | None, volume: int | None, solo: str | None = None
    ) -> Session:
        async with self._lock:
            if self.session is not None:
                if self.session.group_id == group_id:
                    self.touch()
                    return self.session
                raise SessionError(
                    f"A calibration session is already running for '{self.session.group_name}'. Stop it first."
                )
            players = await self._client.players()
            index = player_index(players)
            group = next((g for g in build_groups(players) if g.group_id == group_id), None)
            if group is None:
                raise SessionError(f"Sync group {group_id} not found")
            members = [m for m in group.members if m in index]
            if not members:
                raise SessionError("The group has no available members")

            volumes = {m: _volume_state(m, index) for m in members}
            queue = await self._snapshot_queue(group_id) if signal else None
            other_queues = await self._other_queues(members, index, group_id) if signal else []
            session = Session(
                group_id=group_id,
                group_name=group.name,
                members=members,
                signal=signal,
                volume=volume,
                volumes=volumes,
                queue=queue,
                other_queues=other_queues,
            )
            if solo is not None and solo not in members:
                raise SessionError(f"{solo} is not a member of '{group.name}'")
            self.session = session
            try:
                # with a solo player the others are silent before the signal starts
                await asyncio.gather(
                    *(
                        self._mute(m, session) if solo is not None and m != solo else self._unmute(m, session)
                        for m in members
                    )
                )
                session.solo = solo
                if signal:
                    session.marker = f"{signal}-{int(time.time() * 1000)}"
                    await self._client.play_media(
                        group_id, self.signal_url(signal, session.marker), "play"
                    )
                    try:
                        await self._client.queue_repeat(group_id, "one")
                    except MaCommandError as err:
                        _LOGGER.warning("Could not loop the test signal: %s", err)
            except MaError:
                _LOGGER.exception("Starting calibration failed, restoring")
                await self._restore(session)
                self.session = None
                raise
            self._start_watchdog()
            self._changed()
            return session

    async def _snapshot_queue(self, queue_id: str) -> QueueSnapshot:
        queue = await self._client.queue_get(queue_id) or {}
        items = await self._client.queue_items(queue_id)
        items = [i for i in items if not _is_signal_item(i)]
        current = queue.get("current_item") or {}
        return QueueSnapshot(
            queue_id=queue_id,
            state=queue.get("state"),
            current_item_id=_item_id(current) if current else None,
            elapsed=float(queue.get("elapsed_time") or 0),
            item_ids=[i for i in (_item_id(x) for x in items) if i],
            uris=[u for u in (_item_uri(x) for x in items) if u],
            repeat_mode=queue.get("repeat_mode"),
        )

    async def _other_queues(
        self, members: list[str], index: dict[str, dict[str, Any]], group_id: str
    ) -> list[str]:
        queues: list[str] = []
        for member in members:
            player = index[member]
            if player.get("playback_state") != "playing":
                continue
            if player.get("active_group") == group_id:
                continue
            try:
                active = await self._client.active_queue(member)
            except MaError:
                continue
            qid = (active or {}).get("queue_id")
            if qid and qid != group_id and qid not in queues:
                queues.append(qid)
        return queues

    # solo / volume -----------------------------------------------------------

    def _require(self, group_id: str | None) -> Session:
        if self.session is None:
            raise SessionError("No calibration session is running. Start one first.")
        if group_id and self.session.group_id != group_id:
            raise SessionError(f"The running session is for '{self.session.group_name}', not {group_id}")
        return self.session

    def _audible_level(self, member: str, session: Session) -> int:
        if session.volume is not None:
            return session.volume
        level = session.volumes.get(member, (None, None))[0]
        return level if level else 30

    async def _unmute(self, member: str, session: Session) -> None:
        """Make a member audible: test volume and not muted.

        Solo is done with volume, not mute: some Sendspin clients implement
        mute by muting the whole system sink, and mute support varies, while
        every player has volume. Mute is only cleared here.
        """
        try:
            await self._client.volume_mute(member, False)
            await asyncio.sleep(self._gap)
        except MaCommandError:
            pass
        await self._client.volume_set(member, self._audible_level(member, session))
        session.muted_by_volume.discard(member)

    async def _mute(self, member: str, session: Session) -> None:
        """Silence a member for solo: volume 0, mute only if volume fails."""
        try:
            await self._client.volume_set(member, 0)
            session.muted_by_volume.add(member)
        except MaCommandError:
            await self._client.volume_mute(member, True)

    async def solo(self, group_id: str | None, player_id: str | None) -> Session:
        async with self._lock:
            session = self._require(group_id)
            if player_id is not None and player_id not in session.members:
                raise SessionError(f"{player_id} is not a member of '{session.group_name}'")
            tasks = []
            for member in session.members:
                if player_id is None or member == player_id:
                    tasks.append(self._unmute(member, session))
                else:
                    tasks.append(self._mute(member, session))
            await asyncio.gather(*tasks)
            session.solo = player_id
            self.touch()
            self._changed()
            return session

    async def set_volume(self, group_id: str | None, volume: int) -> Session:
        async with self._lock:
            session = self._require(group_id)
            session.volume = max(0, min(100, int(volume)))
            await asyncio.gather(
                *(
                    self._client.volume_set(m, session.volume)
                    for m in session.members
                    if m not in session.muted_by_volume
                )
            )
            self.touch()
            self._changed()
            return session

    # stop / restore ----------------------------------------------------------

    async def stop(self, group_id: str | None = None) -> dict[str, Any]:
        async with self._lock:
            if self.session is None:
                return {"restored": False, "warnings": []}
            if group_id and self.session.group_id != group_id:
                raise SessionError(f"The running session is for '{self.session.group_name}'")
            session = self.session
            report = await self._restore(session)
            self.session = None
            self._stop_watchdog()
            self.last_report = report
            self._changed()
            return report

    async def _restore(self, session: Session) -> dict[str, Any]:
        warnings: list[str] = []

        async def attempt(label: str, coro) -> bool:
            try:
                await coro
                return True
            except MaError as err:
                _LOGGER.warning("Restore step %s failed: %s", label, err)
                warnings.append(f"{label}: {err}")
                return False

        gid = session.group_id
        if session.queue is not None:
            # fade the audible members out instead of cutting the signal
            audible = [m for m in session.members if m not in session.muted_by_volume]
            level = session.volume if session.volume is not None else 30
            for factor in (0.5, 0.25, 0.0):
                for member in audible:
                    try:
                        await self._client.volume_set(member, int(level * factor))
                    except MaError:
                        pass
                await asyncio.sleep(self._gap)
            await attempt("stop test signal", self._client.queue_stop(gid))

        async def restore_member(member: str, level: int | None, muted: bool | None) -> None:
            # mute first, volume last (see COMMAND_GAP_S)
            if muted is not None:
                try:
                    await self._client.volume_mute(member, bool(muted))
                    await asyncio.sleep(self._gap)
                except MaCommandError:
                    pass  # player has no mute control; volume restore covers it
                except MaError as err:
                    warnings.append(f"mute {member}: {err}")
            if level is not None:
                await attempt(f"volume {member}", self._client.volume_set(member, level))

        await asyncio.gather(
            *(restore_member(m, lv, mu) for m, (lv, mu) in session.volumes.items())
        )
        # repeat the volume once things settled, in case a client raced
        await asyncio.sleep(self._settle)
        for member, (level, _muted) in session.volumes.items():
            if level is not None:
                try:
                    await self._client.volume_set(member, level)
                except MaError:
                    pass

        if session.queue is not None:
            await self._restore_queue(session.queue, attempt, warnings)

        for qid in session.other_queues:
            await attempt(f"resume {qid}", self._client.queue_resume(qid))

        return {
            "restored": True,
            "warnings": warnings,
        }

    async def _restore_queue(self, snap: QueueSnapshot, attempt, warnings: list[str]) -> None:
        gid = snap.queue_id
        try:
            items = await self._client.queue_items(gid)
        except MaError as err:
            warnings.append(f"read queue: {err}")
            return
        ids_now = {_item_id(i) for i in items}
        originals_present = bool(snap.item_ids) and all(i in ids_now for i in snap.item_ids)

        if snap.repeat_mode:
            await attempt("repeat mode", self._client.queue_repeat(gid, snap.repeat_mode))

        rebuilt = False
        if originals_present:
            if snap.state == "playing" and snap.current_item_id:
                # move playback off the test item first: MA ignores deleting an
                # item that is loaded in the player's buffer
                await attempt(
                    "resume playback",
                    self._client.play_index(gid, snap.current_item_id, int(snap.elapsed)),
                )
            for item in items:
                if _item_id(item) and _item_id(item) not in snap.item_ids:
                    await attempt("remove test signal", self._client.delete_item(gid, _item_id(item)))
            try:
                left = [
                    i for i in await self._client.queue_items(gid) if _item_id(i) not in snap.item_ids
                ]
            except MaError:
                left = []
            if left and snap.state != "playing" and snap.uris:
                # the stopped test item is still "in buffer": rebuild the same items
                await attempt("clear queue", self._client.queue_clear(gid))
                await attempt("rebuild queue", self._client.play_media(gid, snap.uris, "add"))
                rebuilt = True
        elif snap.uris:
            warnings.append("MA cleared the finished queue; it was rebuilt (playback position lost)")
            await attempt("clear queue", self._client.queue_clear(gid))
            await attempt("rebuild queue", self._client.play_media(gid, snap.uris, "add"))
            rebuilt = True
        else:
            await attempt("clear queue", self._client.queue_clear(gid))

        try:
            after = await self._client.queue_items(gid)
        except MaError:
            return
        if originals_present and not rebuilt:
            leftover = [i for i in after if _item_id(i) not in snap.item_ids]
        else:
            leftover = after if len(after) != len(snap.uris) else []
        if leftover or any(_is_signal_item(i) for i in after):
            warnings.append("The group queue differs from before (test signal may still be in it)")

    # watchdog ----------------------------------------------------------------

    def _start_watchdog(self) -> None:
        self._stop_watchdog()
        self._watchdog = asyncio.get_running_loop().create_task(self._watch())

    def _stop_watchdog(self) -> None:
        task, self._watchdog = self._watchdog, None
        if task and task is not asyncio.current_task():
            task.cancel()

    def _session_timeout(self, session: Session) -> float:
        if session.signal in ("noise", "soft", "musical", "pad"):
            return min(self._timeout_s, NOISE_TIMEOUT_S)
        return self._timeout_s

    async def _watch(self) -> None:
        while self.session is not None:
            await asyncio.sleep(min(30.0, self._timeout_s / 4))
            session = self.session
            if session and time.time() - session.last_activity > self._session_timeout(session):
                _LOGGER.info("Calibration session idle, auto-restoring %s", session.group_id)
                self._watchdog = None
                await self.stop()
                return
