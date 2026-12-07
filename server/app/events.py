"""Real-time notification & remote high-risk approval hub driven by Antigravity Hooks."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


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

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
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


class EventHub:
    """Broadcasts Stop notifications and coordinates interactive PreToolUse mobile approvals."""

    MAX_NOTIFICATIONS = 40

    def __init__(self, persist_path: Path) -> None:
        self.persist_path = persist_path
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._notifications: list[dict[str, Any]] = self._load_notifications()
        self._approvals: dict[str, PendingApproval] = {}
        self._stop_requests: dict[str, tuple[float, float]] = {}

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

    def _save_notifications(self) -> None:
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.persist_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._notifications[: self.MAX_NOTIFICATIONS], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.persist_path)
        except Exception:
            pass

    @property
    def active_subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"event": event_type, "data": payload}
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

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
    ) -> dict[str, Any]:
        ts = float(created_at_ts) if created_at_ts is not None else time.time()
        now = int(ts)
        item = {
            "id": uuid.uuid4().hex[:14],
            "kind": kind,
            "conversation_id": conversation_id,
            "title": title or "Antigravity 会话",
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
        return len(read_ids)

    def broadcast_conversation_state(self, conversation_id: str, run_state: str) -> None:
        if not conversation_id or not run_state:
            return
        self._broadcast(
            "conversation_state",
            {"conversation_id": conversation_id, "run_state": run_state},
        )

    def request_stop(self, conversation_id: str, ttl_seconds: float = 90.0) -> None:
        cid = (conversation_id or "").strip()
        if not cid:
            return
        now = time.time()
        self._stop_requests[cid] = (now, now + max(5.0, float(ttl_seconds)))
        # Immediately cancel any pending mobile approval for this conversation so hooks unblock cleanly
        for ap_id, ap in list(self._approvals.items()):
            if ap.conversation_id == cid and not ap.future.done():
                self.resolve_approval(ap_id, "deny", "用户已从手机端点击停止")

    def is_stop_requested(self, conversation_id: str) -> bool:
        cid = (conversation_id or "").strip()
        if not cid:
            return False
        entry = self._stop_requests.get(cid)
        if entry is None:
            return False
        _req_at, exp = entry
        if exp <= time.time():
            self._stop_requests.pop(cid, None)
            return False
        return True

    def clear_stop(self, conversation_id: str, *, min_age_seconds: float = 0.0) -> None:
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
        return len(read_ids)

    def clear_notifications(self) -> int:
        count = len(self._notifications)
        self._notifications = []
        self._save_notifications()
        self._broadcast("notifications_cleared", {"ok": True})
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
        approval = PendingApproval(
            id=ap_id,
            conversation_id=conversation_id,
            conversation_title=conversation_title or "Antigravity 会话",
            project_name=project_name or "",
            tool_name=tool_name,
            command_preview=command_preview[:400],
            risk_reason=risk_reason,
            created_at=now,
            expires_at=now + timeout_seconds,
            future=fut,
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
