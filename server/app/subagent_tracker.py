"""Real-time active subagent tracker combining live Hook events with transcript inspection."""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.indexer.transcript_parser import extract_live_activity, read_jsonl

_CREATED_SUBAGENT_RE = re.compile(r'"conversationId"\s*:\s*"([a-zA-Z0-9_-]{8,})"')
_SENDER_RE = re.compile(r"sender=([a-zA-Z0-9_-]{8,})")
_STALE_CHECK_SECONDS = 20.0
_HARD_TTL_SECONDS = 6 * 3600.0  # safety upper bound if a stop hook was ever missed


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_arg_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].strip()
    return s


def extract_spawned_subagent_roles(parent_rows: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Map child conversationId -> {role, model, started_at} from parent transcript rows."""
    roles: dict[str, dict[str, str]] = {}
    pending_spawns: list[dict[str, str]] = []

    for row in parent_rows:
        rtype = row.get("type")
        if rtype == "PLANNER_RESPONSE":
            for tc in row.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                if tc.get("name") == "invoke_subagent":
                    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    role = _parse_arg_str(args.get("Role")) or _parse_arg_str(args.get("TypeName"))
                    model = _parse_arg_str(args.get("Model"))
                    pending_spawns.append(
                        {
                            "role": role,
                            "model": "" if model in ("", "inherit") else model,
                            "started_at": str(row.get("created_at") or ""),
                        }
                    )
        elif rtype == "GENERIC":
            content = str(row.get("content") or "")
            if "Created the following subagent" in content:
                m = _CREATED_SUBAGENT_RE.search(content)
                if m:
                    child_id = m.group(1)
                    meta = pending_spawns.pop(0) if pending_spawns else {}
                    roles[child_id] = {
                        "role": meta.get("role", ""),
                        "model": meta.get("model", ""),
                        "started_at": meta.get("started_at") or str(row.get("created_at") or ""),
                    }
    return roles


def extract_unfinished_spawned_children(
    parent_rows: list[dict[str, Any]], *, max_candidates: int = 6
) -> list[dict[str, str]]:
    """Find recently invoked subagents in parent transcript that have not yet posted a reply back."""
    roles = extract_spawned_subagent_roles(parent_rows)
    if not roles:
        return []
    replied_ids: set[str] = set()
    for row in parent_rows:
        if row.get("type") == "SYSTEM_MESSAGE":
            content = str(row.get("content") or "")
            for m in _SENDER_RE.finditer(content):
                replied_ids.add(m.group(1))
    unfinished = [
        {"child_id": cid, **meta}
        for cid, meta in roles.items()
        if cid not in replied_ids
    ]
    return unfinished[-max_candidates:]


def inspect_child_transcript_snapshot(
    brain_dir: Path,
    child_id: str,
    cache: dict[str, tuple[tuple[int, int], dict[str, Any]]],
) -> dict[str, Any]:
    """Read a child subagent's latest live activity, model & step count with mtime caching."""
    t_path = brain_dir / child_id / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        st = t_path.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}

    cached = cache.get(child_id)
    if cached and cached[0] == sig:
        return dict(cached[1])

    rows = read_jsonl(t_path)
    if not rows:
        return {}

    act = extract_live_activity(rows) or {}
    latest_model = ""
    started_at = str(rows[0].get("created_at") or "")
    for r in reversed(rows):
        m = r.get("model")
        if m:
            latest_model = str(m).strip()
            break

    snap = {
        "status_label": str(act.get("focus") or act.get("label") or "").strip(),
        "step_count": int(act.get("step_count") or 0),
        "model": latest_model,
        "started_at": started_at,
        "updated_at": str(act.get("updated_at") or rows[-1].get("created_at") or ""),
    }
    if len(cache) > 128:
        cache.clear()
    cache[child_id] = (sig, snap)
    return dict(snap)


@dataclass
class _TrackedSubagent:
    child_id: str
    parent_id: str
    title: str = ""
    model: str = ""
    status_label: str = ""
    started_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)
    last_seen_mono: float = field(default_factory=time.monotonic)
    last_verified_mono: float = field(default_factory=time.monotonic)


class SubagentTracker:
    """In-memory tracker of active child/workflow subagents keyed by parent conversation."""

    def __init__(self, brain_dir: Path, *, tail_engine: Any = None) -> None:
        self.brain_dir = brain_dir
        self._tail_engine = tail_engine
        self._lock = threading.Lock()
        self._active: dict[str, _TrackedSubagent] = {}  # child_id -> record
        self._snap_cache: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
        self._role_cache: dict[str, tuple[tuple[int, int], dict[str, dict[str, str]]]] = {}

    def _lookup_role_from_parent(self, parent_id: str, child_id: str) -> dict[str, str]:
        if self._tail_engine is not None:
            roles = self._tail_engine.get_spawned_subagent_roles(parent_id)
            return dict(roles.get(child_id, {}))
        p_path = self.brain_dir / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
        try:
            st = p_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        cached = self._role_cache.get(parent_id)
        if cached and cached[0] == sig:
            return dict(cached[1].get(child_id, {}))
        rows = read_jsonl(p_path)
        roles = extract_spawned_subagent_roles(rows)
        if len(self._role_cache) > 64:
            self._role_cache.clear()
        self._role_cache[parent_id] = (sig, roles)
        return dict(roles.get(child_id, {}))

    def mark_running(
        self,
        *,
        parent_id: str,
        child_id: str,
        title: str = "",
        model: str = "",
        started_at: str = "",
    ) -> None:
        if not parent_id or not child_id or parent_id == child_id:
            return
        now_m = time.monotonic()
        now_s = _now_iso()
        role_meta = self._lookup_role_from_parent(parent_id, child_id)
        clean_title = (role_meta.get("role") or title or "").strip()
        if len(clean_title) > 56:
            clean_title = clean_title[:55].rstrip() + "…"
        clean_model = (model or role_meta.get("model") or "").strip()
        clean_start = (started_at or role_meta.get("started_at") or now_s).strip()

        with self._lock:
            existing = self._active.get(child_id)
            if existing:
                existing.parent_id = parent_id
                if clean_title and (not existing.title or existing.title == "子代理"):
                    existing.title = clean_title
                if clean_model:
                    existing.model = clean_model
                existing.updated_at = now_s
                existing.last_seen_mono = now_m
                existing.last_verified_mono = now_m
            else:
                self._active[child_id] = _TrackedSubagent(
                    child_id=child_id,
                    parent_id=parent_id,
                    title=clean_title or "子代理",
                    model=clean_model,
                    started_at=clean_start,
                    updated_at=now_s,
                    last_seen_mono=now_m,
                    last_verified_mono=now_m,
                )

    def mark_stopped(self, child_id: str) -> bool:
        if not child_id:
            return False
        with self._lock:
            removed = self._active.pop(child_id, None)
        return removed is not None

    def get_stale_candidates(self, parent_id: str) -> list[str]:
        """Return child IDs that have not been verified recently so caller can confirm live runState."""
        now_m = time.monotonic()
        out: list[str] = []
        with self._lock:
            for rec in list(self._active.values()):
                if rec.parent_id != parent_id:
                    continue
                if (now_m - rec.last_seen_mono) > _HARD_TTL_SECONDS:
                    self._active.pop(rec.child_id, None)
                    continue
                if (now_m - rec.last_verified_mono) >= _STALE_CHECK_SECONDS:
                    rec.last_verified_mono = now_m
                    out.append(rec.child_id)
        return out

    def list_for_parent(self, parent_id: str) -> list[dict[str, Any]]:
        if not parent_id:
            return []
        now_m = time.monotonic()
        with self._lock:
            recs = [
                rec
                for rec in list(self._active.values())
                if rec.parent_id == parent_id and (now_m - rec.last_seen_mono) <= _HARD_TTL_SECONDS
            ]
        if not recs:
            return []

        items: list[dict[str, Any]] = []
        for rec in sorted(recs, key=lambda r: r.started_at):
            snap = inspect_child_transcript_snapshot(self.brain_dir, rec.child_id, self._snap_cache)
            model = snap.get("model") or rec.model
            started_at = rec.started_at or snap.get("started_at") or _now_iso()
            status_label = snap.get("status_label") or rec.status_label or "后台运行中…"
            items.append(
                {
                    "id": rec.child_id,
                    "title": rec.title or "子代理",
                    "model": model,
                    "status_label": status_label,
                    "step_count": int(snap.get("step_count") or 0),
                    "started_at": started_at,
                    "updated_at": snap.get("updated_at") or rec.updated_at,
                }
            )
        return items
