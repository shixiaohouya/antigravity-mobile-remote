"""macOS native BSD `kqueue` vnode file watcher + shared per-conversation SSE fan-out hub.

Replaces busy 0.4s/0.5s polling loops across all clients with:
1. `KQueueWatcher`: single lightweight daemon thread backed by `select.kqueue()`
   (zero third-party dependencies; gracefully degrades to wake-on-timeout when unavailable).
2. `ConversationStreamHub`: exactly ONE producer per watched `conversation_id`, regardless of
   how many mobile tabs/devices subscribe. Parses each transcript append once, shares LS
   runState verification, wakes instantly on Hook events & kqueue writes, and keeps strict
   wall-clock 8s heartbeats.
"""

from __future__ import annotations

import asyncio
import os
import select
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.json_fast import dumps_str

_HAS_KQUEUE = hasattr(select, "kqueue") and hasattr(select, "KQ_FILTER_VNODE")
_VNODE_FFLAGS = (
    (
        getattr(select, "KQ_NOTE_WRITE", 0)
        | getattr(select, "KQ_NOTE_EXTEND", 0)
        | getattr(select, "KQ_NOTE_DELETE", 0)
        | getattr(select, "KQ_NOTE_RENAME", 0)
        | getattr(select, "KQ_NOTE_ATTRIB", 0)
    )
    if _HAS_KQUEUE
    else 0
)
_O_EVTONLY = getattr(os, "O_EVTONLY", os.O_RDONLY)


@dataclass
class _WatchEntry:
    path: Path
    fd: int
    callbacks: dict[int, Callable[[], None]] = field(default_factory=dict)


class KQueueWatcher:
    """Single-thread BSD kqueue vnode watcher returning thread-safe unsubscribe handles."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._next_token = 0
        self._by_path: dict[str, _WatchEntry] = {}
        self._by_fd: dict[int, _WatchEntry] = {}
        self._kq: Any = None
        self._wake_r = -1
        self._wake_w = -1
        self._thread: Optional[threading.Thread] = None

        if _HAS_KQUEUE:
            try:
                self._kq = select.kqueue()
                self._wake_r, self._wake_w = os.pipe()
                os.set_blocking(self._wake_r, False)
                os.set_blocking(self._wake_w, False)
                ev = select.kevent(
                    self._wake_r,
                    filter=select.KQ_FILTER_READ,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                )
                self._kq.control([ev], 0)
                self._thread = threading.Thread(
                    target=self._run_loop, name="agy-kqueue", daemon=True
                )
                self._thread.start()
            except OSError:
                self._cleanup_fds_locked()

    @property
    def active(self) -> bool:
        return self._kq is not None and not self._closed

    def is_watching(self, path: Path) -> bool:
        key = str(path)
        with self._lock:
            return self.active and key in self._by_path

    def _wake_thread(self) -> None:
        if self._wake_w >= 0:
            try:
                os.write(self._wake_w, b"\x01")
            except OSError:
                pass

    def watch(self, path: Path, callback: Callable[[], None]) -> Callable[[], None]:
        """Watch a file or directory for write/extend/delete/rename; returns idempotent unwatch fn."""
        key = str(path)
        with self._lock:
            if not self.active:
                return lambda: None
            self._next_token += 1
            tok = self._next_token
            entry = self._by_path.get(key)
            if entry is not None:
                entry.callbacks[tok] = callback
            else:
                try:
                    fd = os.open(key, _O_EVTONLY)
                except OSError:
                    return lambda: None
                try:
                    ev = select.kevent(
                        fd,
                        filter=select.KQ_FILTER_VNODE,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        fflags=_VNODE_FFLAGS,
                    )
                    self._kq.control([ev], 0)
                except OSError:
                    os.close(fd)
                    return lambda: None
                entry = _WatchEntry(path=path, fd=fd, callbacks={tok: callback})
                self._by_path[key] = entry
                self._by_fd[fd] = entry

        unwatched = False

        def _unwatch() -> None:
            nonlocal unwatched
            if unwatched:
                return
            unwatched = True
            with self._lock:
                cur = self._by_path.get(key)
                if cur is None:
                    return
                cur.callbacks.pop(tok, None)
                if not cur.callbacks:
                    self._remove_entry_locked(key, cur)

        return _unwatch

    def _remove_entry_locked(self, key: str, entry: _WatchEntry) -> None:
        self._by_path.pop(key, None)
        self._by_fd.pop(entry.fd, None)
        try:
            os.close(entry.fd)  # Closing fd automatically detaches its kevent from kqueue
        except OSError:
            pass

    def _rearm_if_replaced_locked(self, entry: _WatchEntry) -> None:
        key = str(entry.path)
        cbs = dict(entry.callbacks)
        self._remove_entry_locked(key, entry)
        if not cbs or self._closed or self._kq is None:
            return
        try:
            fd = os.open(key, _O_EVTONLY)
        except OSError:
            return
        try:
            ev = select.kevent(
                fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=_VNODE_FFLAGS,
            )
            self._kq.control([ev], 0)
            new_entry = _WatchEntry(path=entry.path, fd=fd, callbacks=cbs)
            self._by_path[key] = new_entry
            self._by_fd[fd] = new_entry
        except OSError:
            os.close(fd)

    def _run_loop(self) -> None:
        rearm_mask = getattr(select, "KQ_NOTE_DELETE", 0) | getattr(select, "KQ_NOTE_RENAME", 0)
        while not self._closed and self._kq is not None:
            try:
                events = self._kq.control(None, 32, 1.0)
            except (OSError, ValueError):
                break
            if not events:
                continue
            to_invoke: list[Callable[[], None]] = []
            with self._lock:
                if self._closed:
                    break
                for ev in events:
                    if ev.ident == self._wake_r:
                        try:
                            while os.read(self._wake_r, 64):
                                pass
                        except OSError:
                            pass
                        continue
                    entry = self._by_fd.get(int(ev.ident))
                    if entry is None:
                        continue
                    to_invoke.extend(entry.callbacks.values())
                    if ev.fflags & rearm_mask:
                        self._rearm_if_replaced_locked(entry)
            for cb in to_invoke:
                try:
                    cb()
                except Exception:
                    pass

    def _cleanup_fds_locked(self) -> None:
        for entry in list(self._by_fd.values()):
            try:
                os.close(entry.fd)
            except OSError:
                pass
        self._by_fd.clear()
        self._by_path.clear()
        for fd in (self._wake_r, self._wake_w):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._wake_r = -1
        self._wake_w = -1
        if self._kq is not None:
            try:
                self._kq.close()
            except OSError:
                pass
            self._kq = None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._wake_thread()
            thr = self._thread
        if thr is not None and thr.is_alive():
            thr.join(timeout=1.5)
        with self._lock:
            self._cleanup_fds_locked()


@dataclass(eq=False)
class _StreamSubscriber:
    queue: asyncio.Queue[Optional[str]]
    cursor: int
    slim: bool
    include_thinking: bool
    last_mod_rev: int = -1
    last_ctx_rev: int = -1
    last_act_rev: int = -1
    last_run_state: str = ""
    last_sub_sig: str = ""
    closed: bool = False


class _ConversationChannel:
    """Single shared watcher loop for one conversation_id fanning out to N SSE subscribers."""

    def __init__(
        self,
        hub: "ConversationStreamHub",
        conversation_id: str,
    ) -> None:
        self.hub = hub
        self.cid = conversation_id
        self.t_path = hub.resolve_watch_path(conversation_id)
        self.subscribers: set[_StreamSubscriber] = set()
        self.wake_event = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.task: Optional[asyncio.Task[None]] = None
        self._unwatch_file: Callable[[], None] = lambda: None
        self._unwatch_dir: Callable[[], None] = lambda: None
        self._watching_file = False
        self._watching_dir = False

        # Shared state across all subscribers
        self.last_file_sig: tuple[int, int] = (-1, -1)
        self.hint_gen: int = 0
        self.last_hint_gen: int = 0
        self.run_state: str = ""
        self.state_gen: int = 0
        self.last_ls_check_mono: float = 0.0
        self.cached_subagents: list[dict[str, Any]] = []
        self.cached_sub_sig: str = "[]"
        self.last_sub_check_mono: float = 0.0
        self._force_ls_check: bool = True

    def signal_wake(
        self, *, new_run_state: Optional[str] = None, transcript_hint: bool = False
    ) -> None:
        if transcript_hint:
            self.hint_gen += 1
        if new_run_state:
            def _apply_state(st_val: str = new_run_state) -> None:
                self.run_state = st_val
                self.state_gen += 1
                self.wake_event.set()

            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is self.loop:
                _apply_state()
                return
            try:
                self.loop.call_soon_threadsafe(_apply_state)
            except RuntimeError:
                self.run_state = new_run_state
                self.state_gen += 1
            return
        try:
            self.loop.call_soon_threadsafe(self.wake_event.set)
        except RuntimeError:
            pass

    def _arm_watches(self) -> None:
        if self.t_path.exists():
            if self._watching_file and not self.hub.watcher.is_watching(self.t_path):
                self._unwatch_file()
                self._unwatch_file = lambda: None
                self._watching_file = False
            if not self._watching_file:
                self._unwatch_file()
                fn = self.hub.watcher.watch(self.t_path, self.signal_wake)
                if self.hub.watcher.is_watching(self.t_path):
                    self._unwatch_file = fn
                    self._watching_file = True
                else:
                    fn()
                    self._unwatch_file = lambda: None
                    self._watching_file = False
            if self._watching_file and self._watching_dir:
                self._unwatch_dir()
                self._unwatch_dir = lambda: None
                self._watching_dir = False
        else:
            if self._watching_file:
                self._unwatch_file()
                self._unwatch_file = lambda: None
                self._watching_file = False
            parent = self.t_path.parent
            if parent.exists():
                if self._watching_dir and not self.hub.watcher.is_watching(parent):
                    self._unwatch_dir()
                    self._unwatch_dir = lambda: None
                    self._watching_dir = False
                if not self._watching_dir:
                    self._unwatch_dir()
                    fn = self.hub.watcher.watch(parent, self.signal_wake)
                    if self.hub.watcher.is_watching(parent):
                        self._unwatch_dir = fn
                        self._watching_dir = True
                    else:
                        fn()
                        self._unwatch_dir = lambda: None
                        self._watching_dir = False
            elif self._watching_dir:
                self._unwatch_dir()
                self._unwatch_dir = lambda: None
                self._watching_dir = False

    def _disarm_watches(self) -> None:
        self._unwatch_file()
        self._unwatch_file = lambda: None
        self._unwatch_dir()
        self._unwatch_dir = lambda: None
        self._watching_file = False
        self._watching_dir = False

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run(), name=f"agy-sse-{self.cid[:8]}")

    async def stop(self) -> None:
        self._disarm_watches()
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None

    async def _run(self) -> None:
        try:
            while self.subscribers:
                self.wake_event.clear()
                self._arm_watches()

                # 1. Single stat() check for transcript.jsonl
                try:
                    st = self.t_path.stat()
                    file_sig = (st.st_mtime_ns, st.st_size)
                except OSError:
                    file_sig = (0, 0)
                    if self._watching_file:
                        self._unwatch_file()
                        self._unwatch_file = lambda: None
                        self._watching_file = False

                hint_changed = self.hint_gen != self.last_hint_gen
                if hint_changed:
                    self.last_hint_gen = self.hint_gen
                transcript_changed = (file_sig != self.last_file_sig) or hint_changed
                if file_sig != self.last_file_sig:
                    self.last_file_sig = file_sig

                # 2. Shared LS runState verification (hook-driven + adaptive fallback interval)
                now = time.monotonic()
                is_active = self.run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
                ls_interval = 4.0 if is_active else 15.0
                if self._force_ls_check or (now - self.last_ls_check_mono) >= ls_interval:
                    self._force_ls_check = False
                    self.last_ls_check_mono = now
                    gen_before = self.state_gen
                    try:
                        checked = await self.hub.fetch_run_state(self.cid, self.run_state)
                        if checked and self.state_gen == gen_before:
                            self.run_state = checked
                    except Exception:
                        if not self.run_state and self.state_gen == gen_before:
                            self.run_state = "RUN_STATE_IDLE"
                eff_run_state = self.hub.apply_stop_override(
                    self.cid, self.run_state or "RUN_STATE_IDLE"
                )

                # 3. Shared subagent check (only on transcript change or active interval)
                sub_interval = 1.8 if (is_active or self.cached_subagents) else 10.0
                if transcript_changed or (now - self.last_sub_check_mono) >= sub_interval:
                    self.last_sub_check_mono = now
                    try:
                        subs = await self.hub.collect_subagents(
                            self.cid, discover_from_transcript=transcript_changed
                        )
                        self.cached_subagents = subs
                        self.cached_sub_sig = dumps_str(subs, sort_keys=True) if subs else "[]"
                    except Exception:
                        pass

                # 4. Pre-encode per (cursor, slim, include_thinking) group so N identical watchers
                #    parse once & serialize once (O(1) CPU per step across N subscribers!)
                subs_snapshot = list(self.subscribers)
                if not subs_snapshot:
                    break

                # Trigger incremental engine sync once before reading snapshots
                fetch_cache: dict[tuple[int, bool, bool], dict[str, Any]] = {}
                frame_cache: dict[tuple[tuple[int, bool, bool], bool], str] = {}
                prewarm_checked = False
                dead: list[_StreamSubscriber] = []

                for sub in subs_snapshot:
                    need_steps_read = (
                        transcript_changed
                        or sub.last_ctx_rev == -1
                        or sub.last_run_state == ""
                    )
                    key = (sub.cursor, sub.slim, sub.include_thinking)
                    data = fetch_cache.get(key)
                    if data is None and need_steps_read:
                        data = await asyncio.to_thread(
                            self.hub.read_steps_delta,
                            self.cid,
                            sub.cursor,
                            sub.slim,
                            sub.include_thinking,
                        )
                        fetch_cache[key] = data
                        if transcript_changed and not prewarm_checked and data.get("steps"):
                            prewarm_checked = True
                            self.hub.on_new_steps(self.cid, data["steps"])

                    steps = data["steps"] if data is not None else []
                    latest_idx = int(data["latest_step_index"]) if data is not None else sub.cursor
                    ctx_rev = int(data.get("ctx_rev", sub.last_ctx_rev)) if data is not None else sub.last_ctx_rev
                    mod_rev = int(data.get("mod_files_rev", sub.last_mod_rev)) if data is not None else sub.last_mod_rev
                    act_rev = int(data.get("act_rev", sub.last_act_rev)) if data is not None else sub.last_act_rev

                    changed = bool(steps) or (
                        eff_run_state != sub.last_run_state
                        or ctx_rev != sub.last_ctx_rev
                        or act_rev != sub.last_act_rev
                        or mod_rev != sub.last_mod_rev
                        or self.cached_sub_sig != sub.last_sub_sig
                    )
                    if not changed:
                        continue

                    # Ensure we have context/live_activity when state changed without transcript_changed
                    if data is None:
                        data = await asyncio.to_thread(
                            self.hub.read_steps_delta,
                            self.cid,
                            sub.cursor,
                            sub.slim,
                            sub.include_thinking,
                        )
                        fetch_cache[key] = data
                        steps = data["steps"]
                        latest_idx = int(data["latest_step_index"])
                        ctx_rev = int(data.get("ctx_rev", 0))
                        mod_rev = int(data.get("mod_files_rev", 0))
                        act_rev = int(data.get("act_rev", 0))

                    # Advance cursor only past finalized steps so live streaming steps re-emit deltas
                    next_cursor = max(sub.cursor, latest_idx)
                    if steps:
                        first_running = next(
                            (
                                int(s["step_index"])
                                for s in steps
                                if s.get("status") == "STEP_STATUS_RUNNING"
                            ),
                            None,
                        )
                        if first_running is not None:
                            next_cursor = max(sub.cursor, first_running - 1)
                    # Keep modified_files present for legacy non-slim clients (ChatView saves incoming.modified_files || [])
                    include_mod = (not sub.slim) or mod_rev != sub.last_mod_rev or sub.last_mod_rev == -1
                    fkey = (key, include_mod)
                    frame = frame_cache.get(fkey)
                    if frame is None:
                        event_payload: dict[str, Any] = {
                            "conversation_id": self.cid,
                            "steps": steps,
                            "latest_step_index": next_cursor,
                            "run_state": eff_run_state,
                            "context": data["context"],
                            "live_activity": data.get("live_activity"),
                            "active_subagents": self.cached_subagents,
                        }
                        if include_mod:
                            event_payload["modified_files"] = data.get("modified_files") or []
                        frame = f"event: update\ndata: {dumps_str(event_payload)}\n\n"
                        frame_cache[fkey] = frame
                    sub.cursor = next_cursor
                    sub.last_run_state = eff_run_state
                    sub.last_ctx_rev = ctx_rev
                    sub.last_mod_rev = mod_rev
                    sub.last_act_rev = act_rev
                    sub.last_sub_sig = self.cached_sub_sig
                    try:
                        sub.queue.put_nowait(frame)
                    except asyncio.QueueFull:
                        sub.closed = True
                        while not sub.queue.empty():
                            try:
                                sub.queue.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        try:
                            sub.queue.put_nowait(None)
                        except asyncio.QueueFull:
                            pass
                        dead.append(sub)

                for d in dead:
                    self.subscribers.discard(d)
                if not self.subscribers:
                    break

                # Wait on kqueue / hook wakeup; adaptive safety poll when kqueue unavailable or file unborn
                is_active_now = eff_run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
                wait_sec = 3.5 if (self.hub.watcher.active and self._watching_file) else 0.5
                if is_active_now and not self._watching_file:
                    wait_sec = 0.35
                try:
                    await asyncio.wait_for(self.wake_event.wait(), timeout=wait_sec)
                except asyncio.TimeoutError:
                    pass
        finally:
            self._disarm_watches()
            self.hub._drop_channel_if_empty(self.cid, self)


class ConversationStreamHub:
    """Manages shared `_ConversationChannel` instances keyed by `conversation_id`."""

    def __init__(
        self,
        *,
        brain_dir: Path,
        watcher: KQueueWatcher,
        read_steps_delta: Callable[[str, int, bool, bool], dict[str, Any]],
        fetch_run_state: Callable[[str, str], Awaitable[str]],
        apply_stop_override: Callable[[str, str], str],
        collect_subagents: Callable[..., Awaitable[list[dict[str, Any]]]],
        on_new_steps: Callable[[str, list[dict[str, Any]]], None],
        resolve_watch_path: Optional[Callable[[str], Path]] = None,
    ) -> None:
        self.brain_dir = brain_dir
        self.watcher = watcher
        self.read_steps_delta = read_steps_delta
        self.fetch_run_state = fetch_run_state
        self.apply_stop_override = apply_stop_override
        self.collect_subagents = collect_subagents
        self.on_new_steps = on_new_steps
        self._resolve_watch_path = resolve_watch_path
        self._channels: dict[str, _ConversationChannel] = {}

    def resolve_watch_path(self, conversation_id: str) -> Path:
        if self._resolve_watch_path is not None:
            return self._resolve_watch_path(conversation_id)
        return (
            self.brain_dir
            / conversation_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )

    @property
    def active_channel_count(self) -> int:
        return len(self._channels)

    def subscribe(
        self,
        conversation_id: str,
        *,
        after_step: int = -1,
        slim: bool = False,
        include_thinking: bool = True,
    ) -> tuple[_StreamSubscriber, Callable[[], None]]:
        ch = self._channels.get(conversation_id)
        if ch is None:
            ch = _ConversationChannel(self, conversation_id)
            self._channels[conversation_id] = ch
        sub = _StreamSubscriber(
            queue=asyncio.Queue(maxsize=64),
            cursor=after_step,
            slim=slim,
            include_thinking=include_thinking,
        )
        ch.subscribers.add(sub)
        ch.start()
        ch.signal_wake()

        def _unsubscribe() -> None:
            ch.subscribers.discard(sub)
            if not ch.subscribers:
                if self._channels.get(conversation_id) is ch:
                    self._channels.pop(conversation_id, None)
                ch.signal_wake()

        return sub, _unsubscribe

    def notify_conversation_state(self, conversation_id: str, run_state: str) -> None:
        ch = self._channels.get(conversation_id)
        if ch is not None:
            ch.signal_wake(new_run_state=run_state)

    def notify_transcript_hint(self, conversation_id: str) -> None:
        ch = self._channels.get(conversation_id)
        if ch is not None:
            ch.signal_wake(transcript_hint=True)

    def _drop_channel_if_empty(self, cid: str, ch: _ConversationChannel) -> None:
        if self._channels.get(cid) is ch and not ch.subscribers:
            self._channels.pop(cid, None)

    async def shutdown(self) -> None:
        channels = list(self._channels.values())
        self._channels.clear()
        for ch in channels:
            await ch.stop()
