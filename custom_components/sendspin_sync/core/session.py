"""Calibration session: snapshot a sync group, play a test signal, solo members,
and restore everything afterwards.

Restore limits (MA 2.10 queue semantics):
- ``play`` inserts the signal after the current item; on a queue that had
  already *ended* MA clears it first. We keep the item URIs and rebuild the
  queue with ``add`` in that case (position within the track is lost), but
  only when the snapshot is complete and exact; otherwise the session refuses
  to play a signal into that queue.
- Restore removes only this session's signal item(s), by id. The queue is only
  cleared and rebuilt when nothing but signal items is left in it, or when it
  still equals the snapshot item for item (no edits during the session).
  Otherwise it is left alone and the report carries a warning.
- Queues larger than ``QUEUE_SNAPSHOT_MAX`` items are never listed or rebuilt.
- A queue that was *paused* comes back stopped on the same item.
- Members that were playing from another queue get that queue resumed.
- The signal is played with repeat "one" so the group never falls through to
  the next queue item at test volume; the previous repeat mode is restored.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .ma_client import MaClient, MaCommandError, MaError, QueueTooLargeError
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
# above this many items the queue is not snapshotted and never rebuilt; the
# restore then only removes the signal item by id
QUEUE_SNAPSHOT_MAX = 2000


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
    ended: bool = False
    count: int | None = None
    # every item was read (not too large, the count matches, every item has an id)
    complete: bool = True
    # complete and every item has a URI: a rebuild gives the same items back
    exact: bool = True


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
    # Secret per session: the signal URL handed to MA carries ``signal_token``
    # (the unauthenticated signal view checks it); ``keepalive_token`` is only
    # returned to the caller that started the session.
    signal_token: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    keepalive_token: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    signal_item_ids: list[str] = field(default_factory=list)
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


def _is_session_item(item: dict[str, Any] | None, session: Session) -> bool:
    """The item plays this session's signal (its URL carries the token)."""
    if not item:
        return False
    if _item_id(item) in session.signal_item_ids:
        return True
    text = json.dumps(item, default=str)
    return SIGNAL_PATH in text and session.signal_token in text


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
        prepare_signal: Callable[[str], Awaitable[Any]] | None = None,
        queue_snapshot_max: int = QUEUE_SNAPSHOT_MAX,
    ) -> None:
        self._prepare_signal = prepare_signal
        self._queue_max = queue_snapshot_max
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

    def signal_url(self, signal: str, token: str) -> str:
        return f"{self._signal_base}{SIGNAL_PATH}{signal}.wav?s={token}"

    def touch(self) -> None:
        if self.session:
            self.session.last_activity = time.time()

    def keepalive(self, token: str) -> bool:
        """Extend the running session, only for the caller that started it."""
        session = self.session
        if session is None or not token:
            return False
        if not hmac.compare_digest(token.encode(), session.keepalive_token.encode()):
            return False
        self.touch()
        return True

    def signal_allowed(self, signal: str, token: str | None) -> bool:
        """May MA fetch this signal with this token (the running session's)?"""
        session = self.session
        if session is None or not token or session.signal != signal:
            return False
        return hmac.compare_digest(token.encode(), session.signal_token.encode())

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
            if solo is not None and solo not in members:
                raise SessionError(f"{solo} is not a member of '{group.name}'")
            if signal and self._prepare_signal is not None:
                # render before touching anything, so MA can fetch it at once
                try:
                    await self._prepare_signal(signal)
                except Exception as err:
                    _LOGGER.exception("Rendering the %s test signal failed", signal)
                    raise SessionError(f"Could not prepare the test signal ({type(err).__name__})") from err

            volumes = {m: _volume_state(m, index) for m in members}
            queue = await self._snapshot_queue(group_id) if signal else None
            if queue is not None and queue.ended and not queue.exact:
                # MA clears an ended queue to play the signal; we could not put it back
                raise SessionError(
                    f"The queue of '{group.name}' has finished ({queue.count} items) and "
                    "Music Assistant would clear it to play the test signal, but it cannot be "
                    "restored exactly (too large, or items without a URI). Clear or restart "
                    "the queue first, or start without a signal."
                )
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
                    await self._client.play_media(
                        group_id, self.signal_url(signal, session.signal_token), "play"
                    )
                    await self._remember_signal_item(session)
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

    async def _remember_signal_item(self, session: Session) -> None:
        """The signal is now the current item: keep its id for the restore."""
        try:
            queue = await self._client.queue_get(session.group_id) or {}
        except MaError:
            return
        current = queue.get("current_item")
        if _is_session_item(current, session) and (item_id := _item_id(current)):
            if item_id not in session.signal_item_ids:
                session.signal_item_ids.append(item_id)

    async def _list_queue(self, queue_id: str) -> list[dict[str, Any]] | None:
        """All items, or None when the queue is too large to list."""
        try:
            return await self._client.queue_items_all(queue_id, self._queue_max)
        except QueueTooLargeError:
            return None

    async def _snapshot_queue(self, queue_id: str) -> QueueSnapshot:
        queue = await self._client.queue_get(queue_id) or {}
        current = queue.get("current_item") or {}
        count = queue.get("items") if isinstance(queue.get("items"), int) else None
        snap = QueueSnapshot(
            queue_id=queue_id,
            state=queue.get("state"),
            current_item_id=_item_id(current) if current else None,
            elapsed=float(queue.get("elapsed_time") or 0),
            item_ids=[],
            uris=[],
            repeat_mode=queue.get("repeat_mode"),
            ended=bool(queue.get("ended")),
            count=count,
        )
        items = None if count is not None and count > self._queue_max else await self._list_queue(queue_id)
        if items is None:
            snap.complete = snap.exact = False
            return snap
        complete = (count is None or len(items) == count) and all(_item_id(i) for i in items)
        items = [i for i in items if not _is_signal_item(i)]
        snap.item_ids = [i for i in (_item_id(x) for x in items) if i]
        snap.uris = [u for u in (_item_uri(x) for x in items) if u]
        snap.complete = complete
        snap.exact = complete and len(snap.uris) == len(items)
        return snap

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
            await self._restore_queue(session, attempt, warnings)

        for qid in session.other_queues:
            await attempt(f"resume {qid}", self._client.queue_resume(qid))

        return {
            "restored": True,
            "warnings": warnings,
        }

    async def _restore_queue(self, session: Session, attempt, warnings: list[str]) -> None:
        snap = session.queue
        assert snap is not None
        gid = snap.queue_id

        if snap.repeat_mode:
            await attempt("repeat mode", self._client.queue_repeat(gid, snap.repeat_mode))

        # the signal item may only have become current after start returned
        await self._remember_signal_item(session)

        if not snap.complete:
            await self._restore_large_queue(session, attempt, warnings)
            return

        try:
            items = await self._list_queue(gid)
        except MaError as err:
            warnings.append(f"read queue: {err}")
            return
        if items is None:
            warnings.append("The group queue grew too large to check; only the test signal was removed")
            await self._restore_large_queue(session, attempt, warnings)
            return

        ids_now = {_item_id(i) for i in items}
        originals_present = all(i in ids_now for i in snap.item_ids)
        rebuilt = False
        if snap.item_ids and not originals_present:
            # MA cleared the (ended) queue to play the signal; a queue that had
            # not ended was emptied or edited by someone else: keep that
            if snap.ended and self._only_signal_items(items) and snap.exact:
                warnings.append("MA cleared the finished queue; it was rebuilt (playback position lost)")
                rebuilt = await self._rebuild(gid, snap, attempt)
            else:
                await self._delete_session_items(session, items, attempt)
                warnings.append("The group queue changed during the session; it was left as it is")
        else:
            if snap.state == "playing" and snap.current_item_id in ids_now:
                # move playback off the test item first: MA ignores deleting an
                # item that is loaded in the player's buffer
                await attempt(
                    "resume playback",
                    self._client.play_index(gid, snap.current_item_id, int(snap.elapsed)),
                )
            await self._delete_session_items(session, items, attempt)
            try:
                after = await self._list_queue(gid)
            except MaError:
                after = None
            left = [i for i in after or [] if _is_session_item(i, session)]
            if left:
                # the stopped test item is still "in buffer" and MA ignored the delete
                if self._only_signal_items(after or []):
                    # the queue was empty before: nothing but test signals to clear
                    rebuilt = await attempt("clear queue", self._client.queue_clear(gid))
                elif snap.exact and self._unchanged(after or [], snap):
                    rebuilt = await self._rebuild(gid, snap, attempt)

        try:
            final = await self._list_queue(gid)
        except MaError:
            return
        if final is None:
            return
        if any(_is_session_item(i, session) for i in final):
            warnings.append("The test signal is still in the group queue; remove it in Music Assistant")
        elif not self._unchanged(final, snap) and not rebuilt and originals_present:
            warnings.append("The group queue differs from before (it was changed during the session)")
        elif rebuilt and [_item_uri(i) for i in final] != snap.uris:
            warnings.append("The rebuilt group queue differs from before")

    async def _restore_large_queue(self, session: Session, attempt, warnings: list[str]) -> None:
        """Too many items to list: put playback back and delete the signal by id."""
        snap = session.queue
        assert snap is not None
        gid = snap.queue_id
        if snap.state == "playing" and snap.current_item_id:
            await attempt(
                "resume playback",
                self._client.play_index(gid, snap.current_item_id, int(snap.elapsed)),
            )
        if not session.signal_item_ids:
            warnings.append("Could not find the test signal in the large group queue; remove it in Music Assistant")
            return
        for item_id in session.signal_item_ids:
            await attempt("remove test signal", self._client.delete_item(gid, item_id))
        try:
            current = (await self._client.queue_get(gid) or {}).get("current_item")
        except MaError:
            return
        if _is_session_item(current, session):
            warnings.append("The test signal is still in the group queue; remove it in Music Assistant")

    @staticmethod
    def _only_signal_items(items: list[dict[str, Any]]) -> bool:
        return all(_is_signal_item(i) for i in items)

    @staticmethod
    def _unchanged(items: list[dict[str, Any]], snap: QueueSnapshot) -> bool:
        """The queue, without signal items, still equals the snapshot in order."""
        return [_item_id(i) for i in items if not _is_signal_item(i)] == snap.item_ids

    async def _delete_session_items(self, session: Session, items: list[dict[str, Any]], attempt) -> None:
        ids = [_item_id(i) for i in items if _is_session_item(i, session)]
        for item_id in dict.fromkeys(i for i in ids if i):
            await attempt("remove test signal", self._client.delete_item(session.group_id, item_id))

    async def _rebuild(self, gid: str, snap: QueueSnapshot, attempt) -> bool:
        """Clear and re-add the snapshot. Callers made sure that is exact."""
        if not await attempt("clear queue", self._client.queue_clear(gid)):
            return False
        if snap.uris:
            return await attempt("rebuild queue", self._client.play_media(gid, snap.uris, "add"))
        return True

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
