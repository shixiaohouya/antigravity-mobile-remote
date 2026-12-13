"""Real-time notification & remote high-risk approval hub driven by Antigravity Hooks."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass
class PendingApproval:
    id: str
    conversation_id: str
    conversation_title: str
    project_name: str
    tool_name: str
    command_preview: str
    risk_reason: str
    created_at: float
    expires_at: float
    future: asyncio.Future[dict[str, Any]] = field(repr=False)
    engine: str = "antigravity"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "engine": self.engine,
            "conversation_id": self.conversation_id,
            "conversation_title": self.conversation_title,
            "project_name": self.project_name,
            "tool_name": self.tool_name,
            "command_preview": self.command_preview,
            "risk_reason": self.risk_reason,
            "created_at": int(self.created_at),
            "expires_at": int(self.expires_at),
            "remaining_seconds": max(0, int(self.expires_at - time.time())),
        }


@dataclass
class PendingQuestion:
    id: str
    conversation_id: str
    conversation_title: str
    project_name: str
    questions: list[dict[str, Any]]
    created_at: float
    expires_at: float
    future: asyncio.Future[dict[str, Any]] = field(repr=False)
    engine: str = "antigravity"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "engine": self.engine,
            "conversation_id": self.conversation_id,
            "conversation_title": self.conversation_title,
            "project_name": self.project_name,
            "questions": self.questions,
            "created_at": int(self.created_at),
            "expires_at": int(self.expires_at),
            "remaining_seconds": max(0, int(self.expires_at - time.time())),
        }


class EventHub:
    """Broadcasts Stop notifications and coordinates interactive PreToolUse mobile approvals."""

    MAX_NOTIFICATIONS = 40

    def __init__(self, persist_path: Path) -> None:
        self.persist_path = persist_path
        self._data_dir = persist_path.parent
        self._subscribers: set[asyncio.Queue[Optional[dict[str, Any]]]] = set()
        self._notifications: list[dict[str, Any]] = self._load_notifications()
        self._approvals: dict[str, PendingApproval] = {}
        self._questions: dict[str, PendingQuestion] = {}
        self._stop_requests: dict[str, tuple[float, float]] = {}
        self._stop_timer_handle: Optional[asyncio.TimerHandle] = None
        self._stop_timer_exp: float = 0.0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._seq_lock = threading.Lock()
        self._save_seq = 0
        self._written_seq = 0
        self._save_lock = threading.Lock()
        self._save_pending = False
        self._stop_sentinel_on = False
        self._online_sentinel_on = False
        self._stop_sentinel_path = self._data_dir / ".stop_active"
        self._online_sentinel_path = self._data_dir / ".mobile_online"
        self._alive_sentinel_path = self._data_dir / ".bridge_alive"
        self._on_unread_change: Optional[Callable[[], None]] = None
        self._on_conv_state: Optional[Callable[[str, str], None]] = None
        self._set_sentinel(self._stop_sentinel_path, False)
        self._set_sentinel(self._online_sentinel_path, False)

    def bind_runtime(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        on_unread_change: Optional[Callable[[], None]] = None,
        on_conversation_state: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._loop = loop
        self._on_unread_change = on_unread_change
        self._on_conv_state = on_conversation_state
        self._set_sentinel(self._alive_sentinel_path, True)
        if self._stop_requests or self._stop_sentinel_on:
            self._sync_stop_sentinel()

    def cleanup_sentinels(self) -> None:
        self._cancel_stop_timer()
        self._stop_sentinel_on = False
        self._online_sentinel_on = False
        for p in (self._stop_sentinel_path, self._online_sentinel_path, self._alive_sentinel_path):
            self._set_sentinel(p, False)

    @staticmethod
    def _set_sentinel(path: Path, active: bool) -> None:
        try:
            if active:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch(exist_ok=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    def _cancel_stop_timer(self) -> None:
        handle = self._stop_timer_handle
        self._stop_timer_handle = None
        self._stop_timer_exp = 0.0
        if handle is not None:
            try:
                handle.cancel()
            except Exception:
                pass

    def _on_stop_timer(self) -> None:
        self._stop_timer_handle = None
        self._stop_timer_exp = 0.0
        self._sync_stop_sentinel()

    def _arm_stop_timer(self, min_exp: float) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if (
            self._stop_timer_handle is not None
            and not self._stop_timer_handle.cancelled()
            and abs(self._stop_timer_exp - min_exp) < 1e-3
        ):
            return

        def _install() -> None:
            self._cancel_stop_timer()
            if not self._stop_requests:
                return
            earliest = min(exp for _req, exp in self._stop_requests.values())
            delay = max(0.05, (earliest - time.time()) + 0.2)
            self._stop_timer_exp = earliest
            self._stop_timer_handle = loop.call_later(delay, self._on_stop_timer)

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            _install()
        else:
            try:
                loop.call_soon_threadsafe(_install)
            except RuntimeError:
                pass

    def _sync_stop_sentinel(self) -> None:
        now = time.time()
        expired = [cid for cid, (_req, exp) in self._stop_requests.items() if exp <= now]
        for cid in expired:
            self._stop_requests.pop(cid, None)
        want = bool(self._stop_requests)
        if want != self._stop_sentinel_on:
            self._stop_sentinel_on = want
            self._set_sentinel(self._stop_sentinel_path, want)
        if want:
            min_exp = min(exp for _req, exp in self._stop_requests.values())
            self._arm_stop_timer(min_exp)
        else:
            self._cancel_stop_timer()

    def _sync_online_sentinel(self) -> None:
        want = bool(self._subscribers)
        if want != self._online_sentinel_on:
            self._online_sentinel_on = want
            self._set_sentinel(self._online_sentinel_path, want)

    def _notify_unread_changed(self) -> None:
        cb = self._on_unread_change
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _load_notifications(self) -> list[dict[str, Any]]:
        if not self.persist_path.exists():
            return []
        try:
            data = json.loads(self.persist_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data[: self.MAX_NOTIFICATIONS]
        except Exception:
            pass
        return []

    def _snapshot_notifications_locked(self) -> tuple[int, str]:
        with self._seq_lock:
            self._save_seq += 1
            seq = self._save_seq
            items = [dict(n) for n in self._notifications[: self.MAX_NOTIFICATIONS]]
            payload = json.dumps(items, ensure_ascii=False, indent=2)
            return seq, payload

    def _write_notifications_sync(self, seq: int, payload: str) -> None:
        with self._save_lock:
            if seq <= self._written_seq:
                return
            try:
                self.persist_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.persist_path.with_suffix(".tmp")
                tmp.write_text(payload, encoding="utf-8")
                tmp.replace(self.persist_path)
                self._written_seq = seq
            except Exception:
                pass

    def _save_notifications(self) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            if not self._save_pending:
                self._save_pending = True

                def _schedule() -> None:
                    self._save_pending = False
                    seq, payload = self._snapshot_notifications_locked()
                    try:
                        loop.run_in_executor(None, self._write_notifications_sync, seq, payload)
                    except RuntimeError:
                        self._write_notifications_sync(seq, payload)

                try:
                    loop.call_soon_threadsafe(_schedule)
                    return
                except RuntimeError:
                    self._save_pending = False
        seq, payload = self._snapshot_notifications_locked()
        self._write_notifications_sync(seq, payload)

    def flush(self) -> None:
        seq, payload = self._snapshot_notifications_locked()
        self._write_notifications_sync(seq, payload)

    @property
    def active_subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> asyncio.Queue[Optional[dict[str, Any]]]:
        q: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        self._sync_online_sentinel()
        return q

    def unsubscribe(self, q: asyncio.Queue[Optional[dict[str, Any]]]) -> None:
        self._subscribers.discard(q)
        self._sync_online_sentinel()

    def _broadcast_on_loop(self, msg: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[Optional[dict[str, Any]]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                while not q.empty():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass
                dead.append(q)
        if dead:
            for q in dead:
                self._subscribers.discard(q)
            self._sync_online_sentinel()

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"event": event_type, "data": payload}
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if self._loop is not None and not self._loop.is_closed() and running is not self._loop:
            try:
                self._loop.call_soon_threadsafe(self._broadcast_on_loop, msg)
                return
            except RuntimeError:
                pass
        self._broadcast_on_loop(msg)

    def push_notification(
        self,
        *,
        conversation_id: str,
        title: str,
        project_name: str,
        snippet: str,
        termination_reason: str = "NO_TOOL_CALL",
        kind: str = "task_done",
        created_at_ts: Optional[float] = None,
        engine: str = "antigravity",
    ) -> dict[str, Any]:
        ts = float(created_at_ts) if created_at_ts is not None else time.time()
        now = int(ts)
        default_title = "Codex 会话" if engine == "codex" else "Antigravity 会话"
        item = {
            "id": uuid.uuid4().hex[:14],
            "engine": engine,
            "kind": kind,
            "conversation_id": conversation_id,
            "title": title or default_title,
            "project_name": project_name or "",
            "snippet": (snippet or "任务已处理完成").strip()[:180],
            "termination_reason": termination_reason,
            "created_at": now,
            "created_at_ts": round(ts, 3),
            "read": False,
        }
        # Keep at most one latest unread notification per conversation so the bell stays clean
        if conversation_id:
            self._notifications = [
                n
                for n in self._notifications
                if not (n.get("conversation_id") == conversation_id and not n.get("read"))
            ]

        self._notifications.insert(0, item)
        self._notifications = self._notifications[: self.MAX_NOTIFICATIONS]
        self._save_notifications()
        self._broadcast("notification", item)
        self._notify_unread_changed()
        return item

    @property
    def has_unread(self) -> bool:
        return any(not n.get("read") for n in self._notifications)

    def list_notifications(self, only_unread: bool = False) -> list[dict[str, Any]]:
        if only_unread:
            return [n for n in self._notifications if not n.get("read")]
        return list(self._notifications)

    def mark_read(self, notification_id: str) -> bool:
        for n in self._notifications:
            if n.get("id") == notification_id:
                if not n.get("read"):
                    n["read"] = True
                    self._save_notifications()
                    self._broadcast(
                        "notifications_read",
                        {
                            "ids": [notification_id],
                            "conversation_id": n.get("conversation_id", ""),
                        },
                    )
                    self._notify_unread_changed()
                return True
        return False

    def mark_read_ids(self, notification_ids: list[str]) -> int:
        id_set = {str(nid) for nid in notification_ids if nid}
        if not id_set:
            return 0
        read_ids: list[str] = []
        for n in self._notifications:
            nid = str(n.get("id") or "")
            if nid in id_set and not n.get("read"):
                n["read"] = True
                read_ids.append(nid)
        if read_ids:
            self._save_notifications()
            self._broadcast("notifications_read", {"ids": read_ids, "conversation_id": ""})
            self._notify_unread_changed()
        return len(read_ids)

    def mark_conversation_read(self, conversation_id: str) -> int:
        read_ids: list[str] = []
        for n in self._notifications:
            if n.get("conversation_id") == conversation_id and not n.get("read"):
                n["read"] = True
                if n.get("id"):
                    read_ids.append(str(n["id"]))
        if read_ids:
            self._save_notifications()
            self._broadcast(
                "notifications_read",
                {"ids": read_ids, "conversation_id": conversation_id},
            )
            self._notify_unread_changed()
        return len(read_ids)

    def broadcast_conversation_state(self, conversation_id: str, run_state: str) -> None:
        if not conversation_id or not run_state:
            return
        self._broadcast(
            "conversation_state",
            {"conversation_id": conversation_id, "run_state": run_state},
        )
        cb = self._on_conv_state
        if cb is not None:
            try:
                cb(conversation_id, run_state)
            except Exception:
                pass

    def request_stop(self, conversation_id: str, ttl_seconds: float = 90.0) -> None:
        cid = (conversation_id or "").strip()
        if not cid:
            return
        now = time.time()
        self._stop_requests[cid] = (now, now + max(5.0, float(ttl_seconds)))
        self._sync_stop_sentinel()
        # Immediately cancel any pending mobile approval or question for this conversation so hooks unblock cleanly
        for ap_id, ap in list(self._approvals.items()):
            if ap.conversation_id == cid and not ap.future.done():
                self.resolve_approval(ap_id, "deny", "用户已从手机端点击停止")
        for q_id, pq in list(self._questions.items()):
            if pq.conversation_id == cid and not pq.future.done():
                self.resolve_question(q_id, {}, cancelled=True, reason="用户已从手机端点击停止")

    def is_stop_requested(self, conversation_id: str) -> bool:
        if self._stop_sentinel_on:
            self._sync_stop_sentinel()
        cid = (conversation_id or "").strip()
        if not cid:
            return False
        entry = self._stop_requests.get(cid)
        if entry is None:
            return False
        _req_at, exp = entry
        if exp <= time.time():
            self._stop_requests.pop(cid, None)
            self._sync_stop_sentinel()
            return False
        return True

    def clear_stop(self, conversation_id: str, *, min_age_seconds: float = 0.0) -> None:
        if self._stop_sentinel_on:
            self._sync_stop_sentinel()
        cid = (conversation_id or "").strip()
        if not cid:
            return
        entry = self._stop_requests.get(cid)
        if entry is None:
            return
        req_at, _exp = entry
        if min_age_seconds > 0.0 and (time.time() - req_at) < min_age_seconds:
            return
        self._stop_requests.pop(cid, None)
        self._sync_stop_sentinel()

    def mark_read_where(self, predicate) -> int:
        read_ids: list[str] = []
        for n in self._notifications:
            if not n.get("read") and predicate(n):
                n["read"] = True
                if n.get("id"):
                    read_ids.append(str(n["id"]))
        if read_ids:
            self._save_notifications()
            self._broadcast("notifications_read", {"ids": read_ids, "conversation_id": ""})
            self._notify_unread_changed()
        return len(read_ids)

    def clear_notifications(self) -> int:
        count = len(self._notifications)
        self._notifications = []
        self._save_notifications()
        self._broadcast("notifications_cleared", {"ok": True})
        self._notify_unread_changed()
        return count

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        now = time.time()
        out = []
        for ap in list(self._approvals.values()):
            if ap.expires_at > now and not ap.future.done():
                out.append(ap.to_public_dict())
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return out

    async def request_approval(
        self,
        *,
        conversation_id: str,
        conversation_title: str,
        project_name: str,
        tool_name: str,
        command_preview: str,
        risk_reason: str,
        timeout_seconds: int = 55,
        require_mobile_online: bool = True,
        engine: str = "antigravity",
    ) -> dict[str, Any]:
        """Suspend PreToolUse hook waiting for mobile Allow/Deny, failing safely to desktop `ask`."""
        if require_mobile_online and self.active_subscriber_count == 0:
            return {
                "decision": "ask",
                "mode": "no_mobile_connected",
                "reason": "手机端未在线，交由电脑桌面端确认",
            }

        loop = asyncio.get_running_loop()
        now = time.time()
        ap_id = uuid.uuid4().hex[:14]
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        default_title = "Codex 会话" if engine == "codex" else "Antigravity 会话"
        approval = PendingApproval(
            id=ap_id,
            conversation_id=conversation_id,
            conversation_title=conversation_title or default_title,
            project_name=project_name or "",
            tool_name=tool_name,
            command_preview=command_preview[:400],
            risk_reason=risk_reason,
            created_at=now,
            expires_at=now + timeout_seconds,
            future=fut,
            engine=engine,
        )
        self._approvals[ap_id] = approval
        self._broadcast("approval_request", approval.to_public_dict())

        try:
            result = await asyncio.wait_for(fut, timeout=timeout_seconds)
            return result
        except asyncio.TimeoutError:
            self._broadcast("approval_resolved", {"id": ap_id, "decision": "timeout"})
            return {
                "decision": "ask",
                "mode": "timeout",
                "reason": "手机端审批超时，已退回电脑桌面端确认",
            }
        finally:
            self._approvals.pop(ap_id, None)

    def resolve_approval(
        self, approval_id: str, decision: str, reason: Optional[str] = None
    ) -> bool:
        ap = self._approvals.get(approval_id)
        if not ap or ap.future.done():
            return False
        normalized = "allow" if decision == "allow" else "deny"
        final_reason = reason or (
            "已由手机端远程放行" if normalized == "allow" else "已由手机端远程拒绝"
        )
        ap.future.set_result(
            {
                "decision": normalized,
                "mode": "mobile_decided",
                "reason": final_reason,
            }
        )
        self._broadcast(
            "approval_resolved",
            {"id": approval_id, "decision": normalized, "reason": final_reason},
        )
        return True

    def list_pending_questions(self) -> list[dict[str, Any]]:
        now = time.time()
        out = []
        for pq in list(self._questions.values()):
            if pq.expires_at > now and not pq.future.done():
                out.append(pq.to_public_dict())
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return out

    async def request_question(
        self,
        *,
        conversation_id: str,
        conversation_title: str,
        project_name: str,
        questions: list[dict[str, Any]],
        timeout_seconds: int = 110,
        require_mobile_online: bool = True,
        engine: str = "antigravity",
    ) -> dict[str, Any]:
        """Suspend ask_question / requestUserInput waiting for mobile choice submission."""
        if require_mobile_online and self.active_subscriber_count == 0:
            return {
                "answered": False,
                "mode": "no_mobile_connected",
                "answers": {},
            }

        loop = asyncio.get_running_loop()
        now = time.time()
        qid = uuid.uuid4().hex[:14]
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        default_title = "Codex 会话" if engine == "codex" else "Antigravity 会话"
        pq = PendingQuestion(
            id=qid,
            conversation_id=conversation_id,
            conversation_title=conversation_title or default_title,
            project_name=project_name or "",
            questions=questions,
            created_at=now,
            expires_at=now + timeout_seconds,
            future=fut,
            engine=engine,
        )
        self._questions[qid] = pq
        self._broadcast("question_request", pq.to_public_dict())

        try:
            return await asyncio.wait_for(fut, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            self._broadcast("question_resolved", {"id": qid, "answered": False, "mode": "timeout"})
            return {"answered": False, "mode": "timeout", "answers": {}}
        finally:
            self._questions.pop(qid, None)

    def resolve_question(
        self,
        question_id: str,
        answers: dict[str, list[str]],
        *,
        cancelled: bool = False,
        reason: Optional[str] = None,
    ) -> bool:
        pq = self._questions.get(question_id)
        if not pq or pq.future.done():
            return False
        payload = {
            "answered": not cancelled,
            "mode": "cancelled" if cancelled else "mobile_answered",
            "answers": {} if cancelled else answers,
            "reason": reason or "",
        }
        fut_loop = pq.future.get_loop()
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is fut_loop:
            pq.future.set_result(payload)
        else:
            fut_loop.call_soon_threadsafe(pq.future.set_result, payload)
        self._broadcast(
            "question_resolved",
            {
                "id": question_id,
                "answered": not cancelled,
                "mode": payload["mode"],
            },
        )
        return True
