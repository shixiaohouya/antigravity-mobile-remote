"""O(delta) incremental tail-reading engine over append-only Antigravity transcript JSONL logs.

Replaces repeated full-file `read_jsonl()` + `hydrate_full_rows()` scans with:
- Per-conversation LRU state keyed by conversation_id (fine-grained per-entry locking).
- Byte-offset tail reads (`os.pread`) with partial-line flush safety and automatic reset on
  inode change or file truncation.
- Single-pass incremental accumulators for context metrics, modified files, live activity,
  spawned/replied subagent tracking, and fallback title/summary.
- Lazy byte-offset sparse index over `transcript_full.jsonl` using fast byte scanning
  (zero full-file JSON deserialization) + `os.pread` single-line hydration (~10us per row).
- Lazy incremental `referenced_paths` set for O(1) 403 cross-directory media authorization.
"""

from __future__ import annotations

import os
import re
import threading
import urllib.parse
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

from app.config import get_context_window_for_model
from app.indexer.transcript_parser import (
    _describe_tool_call_cn,
    _unquote_arg,
    extract_clean_user_text,
    extract_mobile_bridge_message,
    extract_top_level_step_index_bytes,
    normalize_step,
    strip_mobile_echo_block,
)
from app.json_fast import loads_bytes

_CREATED_SUBAGENT_RE = re.compile(r'"conversationId"\s*:\s*"([a-zA-Z0-9_-]{8,})"')
_SENDER_RE = re.compile(r"sender=([a-zA-Z0-9_-]{8,})")
_FILE_URI_RE = re.compile(r"file://[^\s)\"'<>]+", re.IGNORECASE)
_MD_FILE_LINK_RE = re.compile(r"\]\((file://[^)\r\n]+)\)", re.IGNORECASE)


def _normalize_ref_path(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("file://"):
        try:
            parsed = urllib.parse.urlparse(s)
            s = urllib.parse.unquote(parsed.path or "")
        except ValueError:
            return ""
    if "#" in s:
        s = s.split("#", 1)[0]
    s = s.rstrip(".,;:!?`])}>\"'")
    return s if s.startswith("/") else ""


def _collect_refs_from_text(text: str, target: set[str]) -> None:
    if not text or "file://" not in text:
        return
    for pattern in (_MD_FILE_LINK_RE, _FILE_URI_RE):
        for m in pattern.finditer(text):
            raw = m.group(1) if pattern is _MD_FILE_LINK_RE else m.group(0)
            clean = _normalize_ref_path(raw)
            if clean:
                target.add(clean)


def _collect_refs_from_row(row: dict[str, Any], target: set[str]) -> None:
    for mp in row.get("media") or ():
        if isinstance(mp, str):
            clean = _normalize_ref_path(mp)
            if clean:
                target.add(clean)
        elif isinstance(mp, dict):
            for k in ("path", "uri", "filePath"):
                val = mp.get(k)
                if isinstance(val, str):
                    clean = _normalize_ref_path(val)
                    if clean:
                        target.add(clean)
    for att in row.get("attachments") or ():
        if isinstance(att, dict) and isinstance(att.get("path"), str):
            clean = _normalize_ref_path(att["path"])
            if clean:
                target.add(clean)
    for tc in row.get("tool_calls") or ():
        if not isinstance(tc, dict):
            continue
        args = tc.get("args") or tc.get("arguments") or {}
        if isinstance(args, dict):
            for key in ("Path", "path", "TargetFile", "AbsolutePath", "file_path"):
                val = _unquote_arg(args.get(key))
                if isinstance(val, str):
                    clean = _normalize_ref_path(val)
                    if clean:
                        target.add(clean)
    content = row.get("content")
    if isinstance(content, str):
        _collect_refs_from_text(content, target)


def _summarize_tool_call(name: str, args: dict[str, Any]) -> str:
    path = args.get("Path") or args.get("path")
    cmd = args.get("CommandLine") or args.get("command")
    summary = args.get("toolSummary")
    focus = args.get("focus")
    if isinstance(summary, str) and summary:
        return f"{name} · {summary}"
    if isinstance(focus, str) and focus:
        return f"{name} · {focus}"
    if isinstance(path, str) and path:
        base = path.rsplit("/", 1)[-1] or path
        return f"{name} · {base}"
    if isinstance(cmd, str) and cmd:
        return f"{name} · {cmd[:48]}"
    return name


def _parse_arg_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = loads_bytes(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].strip()
    return s


def _make_slim_step(step: dict[str, Any], *, include_thinking: bool) -> Optional[dict[str, Any]]:
    """Strip unrendered fields (tool_result, usage, full tool_calls args) while keeping UI fidelity."""
    kind = step.get("kind")
    if kind == "tool_result":
        return None
    if kind == "assistant":
        raw_tcs = step.get("tool_calls") or ()
        slim_tcs = [
            {
                "name": str(tc.get("name") or ""),
                "summary": _summarize_tool_call(
                    str(tc.get("name") or ""),
                    tc.get("args") if isinstance(tc.get("args"), dict) else {},
                ),
            }
            for tc in raw_tcs
            if isinstance(tc, dict)
        ]
        thinking_str = str(step.get("thinking") or "")
        out: dict[str, Any] = {
            "step_index": step["step_index"],
            "kind": "assistant",
            "status": step.get("status", "DONE"),
            "created_at": step.get("created_at", ""),
            "model": step.get("model"),
            "content": step.get("content", ""),
            "tool_calls": slim_tcs,
            "has_thinking": bool(thinking_str.strip()),
        }
        if include_thinking and thinking_str:
            out["thinking"] = thinking_str
        return out
    return step


def _infer_raw_type_from_step(step: dict[str, Any]) -> str:
    kind = step.get("kind")
    if kind == "assistant":
        return "PLANNER_RESPONSE"
    if kind == "tool_result":
        return "GENERIC"
    if kind == "user":
        return "SYSTEM_MESSAGE" if step.get("origin") == "mobile" else "USER_INPUT"
    if kind == "system":
        sub = str(step.get("subtype") or "").upper()
        if sub in ("ERROR_MESSAGE", "CHECKPOINT"):
            return sub
    return ""


class _ConversationTailState:
    """Incremental parsed state for a single conversation's transcript.jsonl & transcript_full.jsonl."""

    __slots__ = (
        "conversation_id",
        "compact_path",
        "full_path",
        "lock",
        # Compact file cursor
        "compact_ino",
        "compact_offset",
        "compact_mtime_ns",
        "compact_size",
        "total_raw_steps",
        "latest_step_index",
        "_prev_raw_step_index",
        "is_monotonic",
        # Step caches (aligned lists of normalized steps that passed normalize_step != None,
        # plus deferred tail-truncated mobile SYSTEM_MESSAGE placeholders resolved on include_full)
        "step_indices",
        "steps_compact",
        "step_trunc_fields",       # pos -> tuple[str, ...] of truncated field names (only when non-empty)
        "step_raw_types",          # pos -> raw transcript row type for truncated rows
        "step_deferred_mobile",    # set[pos] for tail-truncated mobile SYSTEM_MESSAGE placeholders
        "hydrated_steps",          # pos -> normalized step hydrated from transcript_full.jsonl
        # Full file sparse offset index (lazy)
        "full_ino",
        "full_offset",
        "full_mtime_ns",
        "full_size",
        "full_offsets",            # step_index -> list[(byte_offset, byte_len)]
        # Context accumulator
        "latest_model",
        "latest_cache_read",
        "latest_input",
        "latest_output",
        "cumulative_total",
        "cumulative_new",
        "model_calls",
        "user_turns",
        "ctx_rev",
        "_ctx_cache",
        # Modified files accumulator
        "mod_files_map",
        "mod_files_rev",
        "_mod_files_cache",
        # Live activity accumulator (current user turn only)
        "turn_focus",
        "turn_tool_label",
        "turn_tool_name",
        "turn_tool_count",
        "turn_latest_ts",
        "turn_has_thinking",
        "act_rev",
        "_act_cache",
        # Subagent tracker accumulator
        "pending_spawns",
        "subagent_roles",
        "replied_ids",
        # Summary accumulator
        "first_user",
        "last_snippet",
        "created_at",
        "updated_at",
        # Referenced paths accumulator (compact updated lazily/online + full scanned lazily on 403)
        "referenced_paths",
        "refs_full_ino",
        "refs_full_offset",
    )

    def __init__(self, conversation_id: str, brain_dir: Path) -> None:
        self.conversation_id = conversation_id
        logs_dir = brain_dir / conversation_id / ".system_generated" / "logs"
        self.compact_path = logs_dir / "transcript.jsonl"
        self.full_path = logs_dir / "transcript_full.jsonl"
        self.lock = threading.Lock()
        self._reset_compact_locked()
        self._reset_full_locked()

    def _reset_compact_locked(self) -> None:
        self.compact_ino = -1
        self.compact_offset = 0
        self.compact_mtime_ns = -1
        self.compact_size = -1
        self.total_raw_steps = 0
        self.latest_step_index = -1
        self._prev_raw_step_index = -1
        self.is_monotonic = True

        self.step_indices: list[int] = []
        self.steps_compact: list[dict[str, Any]] = []
        self.step_trunc_fields: dict[int, tuple[str, ...]] = {}
        self.step_raw_types: dict[int, str] = {}
        self.step_deferred_mobile: set[int] = set()
        self.hydrated_steps: dict[int, dict[str, Any]] = {}

        self.latest_model: Optional[str] = None
        self.latest_cache_read = 0
        self.latest_input = 0
        self.latest_output = 0
        self.cumulative_total = 0
        self.cumulative_new = 0
        self.model_calls = 0
        self.user_turns = 0
        self.ctx_rev = 0
        self._ctx_cache: Optional[dict[str, Any]] = None

        self.mod_files_map: dict[str, dict[str, Any]] = {}
        self.mod_files_rev = 0
        self._mod_files_cache: Optional[list[dict[str, Any]]] = None

        self.turn_focus = ""
        self.turn_tool_label = ""
        self.turn_tool_name = ""
        self.turn_tool_count = 0
        self.turn_latest_ts = ""
        self.turn_has_thinking = False
        self.act_rev = 0
        self._act_cache: Optional[dict[str, Any]] = None

        self.pending_spawns: list[dict[str, str]] = []
        self.subagent_roles: dict[str, dict[str, str]] = {}
        self.replied_ids: set[str] = set()

        self.first_user = ""
        self.last_snippet = ""
        self.created_at = ""
        self.updated_at = ""

        self.referenced_paths: set[str] = set()

    def _reset_full_locked(self) -> None:
        self.full_ino = -1
        self.full_offset = 0
        self.full_mtime_ns = -1
        self.full_size = -1
        self.full_offsets: dict[int, list[tuple[int, int]]] = {}
        self.refs_full_ino = -1
        self.refs_full_offset = 0

    def _reset_turn_activity_locked(self) -> None:
        self.turn_focus = ""
        self.turn_tool_label = ""
        self.turn_tool_name = ""
        self.turn_tool_count = 0
        self.turn_latest_ts = ""
        self.turn_has_thinking = False
        self.act_rev += 1
        self._act_cache = None

    def _ingest_compact_row_locked(self, row: dict[str, Any]) -> None:
        self.total_raw_steps += 1
        raw_step_idx = row.get("step_index")
        step_index = int(raw_step_idx) if raw_step_idx is not None else 0
        if self.total_raw_steps > 1 and step_index < self._prev_raw_step_index:
            self.is_monotonic = False
        self._prev_raw_step_index = step_index
        if step_index > self.latest_step_index:
            self.latest_step_index = step_index

        rtype = str(row.get("type") or "")
        ts = str(row.get("created_at") or "")
        if ts:
            if not self.created_at:
                self.created_at = ts
            self.updated_at = ts

        # 1. Context metrics + Live activity + Summary + Subagents + Modified files (single pass!)
        if rtype == "USER_INPUT":
            self.user_turns += 1
            self.ctx_rev += 1
            self._ctx_cache = None
            self._reset_turn_activity_locked()
            raw_c = str(row.get("content") or "")
            text, _ = extract_clean_user_text(raw_c)
            if text:
                if not self.first_user:
                    self.first_user = text
                self.last_snippet = text

        elif rtype == "SYSTEM_MESSAGE":
            raw_c = str(row.get("content") or "")
            if extract_mobile_bridge_message(raw_c) is not None:
                self.user_turns += 1
                self.ctx_rev += 1
                self._ctx_cache = None
                self._reset_turn_activity_locked()
            if "sender=" in raw_c:
                for m in _SENDER_RE.finditer(raw_c):
                    self.replied_ids.add(m.group(1))

        elif rtype == "PLANNER_RESPONSE":
            if row.get("model"):
                m_str = str(row["model"])
                if m_str != self.latest_model:
                    self.latest_model = m_str
                    self.ctx_rev += 1
                    self._ctx_cache = None
            if (
                "input_tokens" in row
                or "cache_read_tokens" in row
                or "output_tokens" in row
            ):
                inp = int(row.get("input_tokens") or 0)
                cache_r = int(row.get("cache_read_tokens") or 0)
                out = int(row.get("output_tokens") or 0)
                self.latest_input = inp
                self.latest_cache_read = cache_r
                self.latest_output = out
                self.cumulative_total += inp + cache_r + out
                self.cumulative_new += inp + out
                self.model_calls += 1
                self.ctx_rev += 1
                self._ctx_cache = None

            if ts:
                self.turn_latest_ts = ts
            thinking_val = row.get("thinking")
            if isinstance(thinking_val, str) and thinking_val.strip():
                if not self.turn_has_thinking:
                    self.turn_has_thinking = True
                    self.act_rev += 1
                    self._act_cache = None

            raw_tools = row.get("tool_calls")
            if isinstance(raw_tools, list) and raw_tools:
                for tc in raw_tools:
                    if not isinstance(tc, dict):
                        continue
                    tname = str(tc.get("name") or "").strip()
                    if not tname:
                        continue
                    args_raw = tc.get("args")
                    args_clean = (
                        {k: _unquote_arg(v) for k, v in args_raw.items()}
                        if isinstance(args_raw, dict)
                        else {}
                    )
                    label = _describe_tool_call_cn(tname, args_clean)
                    if tname == "update_focus":
                        self.turn_focus = label
                    else:
                        self.turn_tool_count += 1
                        self.turn_tool_name = tname
                        self.turn_tool_label = label
                    self.act_rev += 1
                    self._act_cache = None

                    if tname == "invoke_subagent" and isinstance(args_raw, dict):
                        role = _parse_arg_str(args_raw.get("Role")) or _parse_arg_str(
                            args_raw.get("TypeName")
                        )
                        model_arg = _parse_arg_str(args_raw.get("Model"))
                        self.pending_spawns.append(
                            {
                                "role": role,
                                "model": "" if model_arg in ("", "inherit") else model_arg,
                                "started_at": ts,
                            }
                        )
                    elif tname in ("write_file", "edit_file"):
                        raw_path = args_clean.get("Path") or args_clean.get("path")
                        if isinstance(raw_path, str) and raw_path.strip():
                            path_str = raw_path.strip()
                            entry = self.mod_files_map.get(path_str)
                            if entry:
                                entry["edit_count"] += 1
                                entry["last_step"] = step_index
                                entry["last_tool"] = tname
                                entry["updated_at"] = ts
                            else:
                                self.mod_files_map[path_str] = {
                                    "path": path_str,
                                    "name": Path(path_str).name,
                                    "edit_count": 1,
                                    "last_step": step_index,
                                    "last_tool": tname,
                                    "updated_at": ts,
                                }
                            self.mod_files_rev += 1
                            self._mod_files_cache = None

            raw_c = row.get("content")
            if isinstance(raw_c, str) and raw_c:
                cleaned_c = strip_mobile_echo_block(raw_c).strip()
                if cleaned_c:
                    self.last_snippet = cleaned_c

        elif rtype == "GENERIC":
            raw_c = row.get("content")
            if isinstance(raw_c, str) and "Created the following subagent" in raw_c:
                m = _CREATED_SUBAGENT_RE.search(raw_c)
                if m:
                    child_id = m.group(1)
                    meta = self.pending_spawns.pop(0) if self.pending_spawns else {}
                    self.subagent_roles[child_id] = {
                        "role": meta.get("role", ""),
                        "model": meta.get("model", ""),
                        "started_at": meta.get("started_at") or ts,
                    }
            # Non-planner tool_calls check (matches extract_modified_files semantics)
            raw_tools = row.get("tool_calls")
            if isinstance(raw_tools, list) and raw_tools:
                for tc in raw_tools:
                    if not isinstance(tc, dict):
                        continue
                    tname = str(tc.get("name") or "")
                    if tname in ("write_file", "edit_file"):
                        args_raw = tc.get("args") or {}
                        if isinstance(args_raw, dict):
                            raw_path = _unquote_arg(args_raw.get("Path") or args_raw.get("path"))
                            if isinstance(raw_path, str) and raw_path.strip():
                                path_str = raw_path.strip()
                                entry = self.mod_files_map.get(path_str)
                                if entry:
                                    entry["edit_count"] += 1
                                    entry["last_step"] = step_index
                                    entry["last_tool"] = tname
                                    entry["updated_at"] = ts
                                else:
                                    self.mod_files_map[path_str] = {
                                        "path": path_str,
                                        "name": Path(path_str).name,
                                        "edit_count": 1,
                                        "last_step": step_index,
                                        "last_tool": tname,
                                        "updated_at": ts,
                                    }
                                self.mod_files_rev += 1
                                self._mod_files_cache = None

        # 2. Collect referenced paths from compact row (cheap substring guarded)
        _collect_refs_from_row(row, self.referenced_paths)

        # 3. Record truncated_fields metadata keyed by compact position `pos` (safe under duplicate rollback step_index)
        fields_tuple: tuple[str, ...] = ()
        tf = row.get("truncated_fields")
        if tf and raw_step_idx is not None:
            if isinstance(tf, list):
                fields_tuple = tuple(str(x) for x in tf if x)
            else:
                fields_tuple = (str(tf),)

        # 4. Normalize once and cache; preserve deferred placeholder for tail-truncated mobile SYSTEM_MESSAGE
        norm = normalize_step(row)
        is_deferred_mobile = False
        if (
            norm is None
            and rtype == "SYSTEM_MESSAGE"
            and "content" in fields_tuple
        ):
            raw_sys = str(row.get("content") or "")
            if "<SYSTEM_MESSAGE>" in raw_sys and (
                "[来自手机端]" in raw_sys or "[手机端附件投喂" in raw_sys
            ):
                norm = {
                    "step_index": step_index,
                    "kind": "user",
                    "origin": "mobile",
                    "status": str(row.get("status", "DONE")),
                    "created_at": ts,
                    "content": "",
                    "media": [],
                    "attachments": [],
                    "truncated": True,
                }
                is_deferred_mobile = True

        if norm is not None:
            pos = len(self.steps_compact)
            self.step_indices.append(step_index)
            self.steps_compact.append(norm)
            if fields_tuple:
                self.step_trunc_fields[pos] = fields_tuple
                self.step_raw_types[pos] = rtype
            if is_deferred_mobile:
                self.step_deferred_mobile.add(pos)

    def sync_compact_locked(self) -> tuple[int, int]:
        """Synchronize state with transcript.jsonl via O(delta) byte-offset read.
        Returns (mtime_ns, size) or (0, 0) if absent."""
        try:
            st = self.compact_path.stat()
        except OSError:
            if self.compact_size != 0:
                self._reset_compact_locked()
                self.compact_size = 0
                self.compact_mtime_ns = 0
            return 0, 0

        ino = st.st_ino
        mtime_ns = st.st_mtime_ns
        size = st.st_size
        if (
            ino == self.compact_ino
            and mtime_ns == self.compact_mtime_ns
            and size == self.compact_size
        ):
            return mtime_ns, size

        # File rotated or truncated -> full clean rebuild
        if ino != self.compact_ino or size < self.compact_offset:
            self._reset_compact_locked()
            self.compact_ino = ino

        delta = size - self.compact_offset
        if delta > 0:
            try:
                fd = os.open(str(self.compact_path), os.O_RDONLY)
            except OSError:
                return 0, 0
            try:
                chunk = os.pread(fd, delta, self.compact_offset)
            finally:
                os.close(fd)

            if chunk:
                consumed = 0
                pos = 0
                clen = len(chunk)
                while pos < clen:
                    nl = chunk.find(b"\n", pos)
                    if nl == -1:
                        tail = chunk[pos:].strip()
                        if not tail:
                            consumed = clen
                            break
                        # Tolerate static files without trailing newline; hold partial lines mid-flush
                        try:
                            obj = loads_bytes(tail)
                        except ValueError:
                            break
                        if isinstance(obj, dict):
                            self._ingest_compact_row_locked(obj)
                        consumed = clen
                        break

                    line = chunk[pos:nl].strip()
                    pos = nl + 1
                    consumed = pos
                    if not line:
                        continue
                    try:
                        obj = loads_bytes(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        self._ingest_compact_row_locked(obj)

                self.compact_offset += consumed
        elif size == self.compact_offset and mtime_ns != self.compact_mtime_ns:
            # Same-size in-place rewrite edge case -> rebuild for strict correctness
            self._reset_compact_locked()
            self.compact_ino = ino
            return self._rebuild_from_zero_locked(st)

        self.compact_mtime_ns = mtime_ns
        self.compact_size = size
        return mtime_ns, size

    def _rebuild_from_zero_locked(self, st: os.stat_result) -> tuple[int, int]:
        try:
            fd = os.open(str(self.compact_path), os.O_RDONLY)
        except OSError:
            return 0, 0
        try:
            data = os.pread(fd, st.st_size, 0) if st.st_size > 0 else b""
        finally:
            os.close(fd)
        pos = 0
        consumed = 0
        dlen = len(data)
        while pos < dlen:
            nl = data.find(b"\n", pos)
            if nl == -1:
                tail = data[pos:].strip()
                if not tail:
                    consumed = dlen
                    break
                try:
                    obj = loads_bytes(tail)
                except ValueError:
                    break
                if isinstance(obj, dict):
                    self._ingest_compact_row_locked(obj)
                consumed = dlen
                break
            line = data[pos:nl].strip()
            pos = nl + 1
            consumed = pos
            if not line:
                continue
            try:
                obj = loads_bytes(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                self._ingest_compact_row_locked(obj)
        self.compact_offset = consumed
        self.compact_mtime_ns = st.st_mtime_ns
        self.compact_size = st.st_size
        return st.st_mtime_ns, st.st_size

    def _sync_full_offsets_locked(self) -> bool:
        """Lazily scan only newly appended bytes of transcript_full.jsonl for step_index offsets
        WITHOUT JSON-parsing full lines."""
        try:
            st = self.full_path.stat()
        except OSError:
            if self.full_size != 0:
                self._reset_full_locked()
                self.full_size = 0
            return False

        ino = st.st_ino
        mtime_ns = st.st_mtime_ns
        size = st.st_size
        if (
            ino == self.full_ino
            and mtime_ns == self.full_mtime_ns
            and size == self.full_size
        ):
            return True

        if ino != self.full_ino or size < self.full_offset or (
            size == self.full_offset and mtime_ns != self.full_mtime_ns
        ):
            self.full_ino = ino
            self.full_offset = 0
            self.full_offsets.clear()
            self.hydrated_steps.clear()
            self.refs_full_ino = -1
            self.refs_full_offset = 0

        delta = size - self.full_offset
        if delta > 0:
            try:
                fd = os.open(str(self.full_path), os.O_RDONLY)
            except OSError:
                return False
            try:
                chunk = os.pread(fd, delta, self.full_offset)
            finally:
                os.close(fd)

            base = self.full_offset
            pos = 0
            consumed = 0
            clen = len(chunk)
            while pos < clen:
                nl = chunk.find(b"\n", pos)
                if nl == -1:
                    tail_stripped = chunk[pos:].strip()
                    if not tail_stripped:
                        consumed = clen
                        break
                    # Only advance offset on trailing line without \n when it parses as a complete JSON object
                    try:
                        obj = loads_bytes(tail_stripped)
                    except ValueError:
                        break
                    if not isinstance(obj, dict):
                        break
                    idx_val = obj.get("step_index")
                    if isinstance(idx_val, int) and not isinstance(idx_val, bool):
                        span = (base + pos, clen - pos)
                        bucket = self.full_offsets.get(idx_val)
                        if bucket is None:
                            self.full_offsets[idx_val] = [span]
                        else:
                            bucket.append(span)
                    consumed = clen
                    break

                line_len = nl - pos
                if line_len > 2:
                    idx_val = extract_top_level_step_index_bytes(chunk[pos:nl])
                    if idx_val is not None:
                        span = (base + pos, line_len)
                        bucket = self.full_offsets.get(idx_val)
                        if bucket is None:
                            self.full_offsets[idx_val] = [span]
                        else:
                            bucket.append(span)
                pos = nl + 1
                consumed = pos
            self.full_offset += consumed

        self.full_mtime_ns = mtime_ns
        self.full_size = size
        return True

    def _hydrate_step_locked(
        self, pos: int, step_index: int, compact_step: dict[str, Any]
    ) -> dict[str, Any]:
        cached = self.hydrated_steps.get(pos)
        if cached is not None:
            return cached
        if not self._sync_full_offsets_locked():
            return compact_step
        spans = self.full_offsets.get(step_index)
        if not spans:
            return compact_step

        expected_type = self.step_raw_types.get(pos, "") or _infer_raw_type_from_step(compact_step)
        expected_ts = str(compact_step.get("created_at") or "")
        expected_kind = str(compact_step.get("kind") or "")

        candidates: list[dict[str, Any]] = []
        try:
            fd = os.open(str(self.full_path), os.O_RDONLY)
            try:
                for off, length in spans:
                    raw = os.pread(fd, length, off)
                    try:
                        full_row = loads_bytes(raw)
                    except ValueError:
                        continue
                    if not isinstance(full_row, dict):
                        continue
                    r_idx = full_row.get("step_index")
                    if not isinstance(r_idx, int) or isinstance(r_idx, bool) or r_idx != step_index:
                        continue
                    if expected_type and str(full_row.get("type") or "") != expected_type:
                        continue
                    candidates.append(full_row)
            finally:
                os.close(fd)
        except OSError:
            return compact_step

        if not candidates:
            return compact_step

        best_row: Optional[dict[str, Any]] = None
        if len(candidates) == 1:
            best_row = candidates[0]
        else:
            e_occ = 0
            t_occ = 0
            for prev_pos in range(pos):
                if self.step_indices[prev_pos] != step_index:
                    continue
                prev_type = self.step_raw_types.get(prev_pos) or _infer_raw_type_from_step(
                    self.steps_compact[prev_pos]
                )
                if expected_type and prev_type != expected_type:
                    continue
                t_occ += 1
                if expected_ts and str(self.steps_compact[prev_pos].get("created_at") or "") == expected_ts:
                    e_occ += 1
            if expected_ts:
                exact = [c for c in candidates if str(c.get("created_at") or "") == expected_ts]
                if exact:
                    best_row = exact[min(e_occ, len(exact) - 1)]
            if best_row is None:
                best_row = candidates[min(t_occ, len(candidates) - 1)]

        norm = normalize_step(best_row)
        if norm is None:
            return compact_step
        if expected_kind and norm.get("kind") != expected_kind:
            return compact_step
        # Evict hydration cache if huge to bound RSS strictly
        if len(self.hydrated_steps) >= 256:
            self.hydrated_steps.clear()
        self.hydrated_steps[pos] = norm
        return norm

    def _needs_hydration(
        self,
        pos: int,
        *,
        slim: bool,
        include_thinking: bool,
    ) -> bool:
        fields = self.step_trunc_fields.get(pos)
        if not fields:
            return False
        rtype = self.step_raw_types.get(pos, "")
        if rtype == "PLANNER_RESPONSE":
            if "content" in fields:
                return True
            if include_thinking and "thinking" in fields:
                return True
            if not slim and "tool_calls" in fields:
                return True
            return False
        if rtype == "USER_INPUT":
            return "content" in fields or "media" in fields
        if rtype in ("SYSTEM_MESSAGE", "ERROR_MESSAGE", "CHECKPOINT"):
            return "content" in fields
        if rtype == "GENERIC":
            if slim:
                return False
            return "content" in fields
        return False

    def get_context_locked(self) -> dict[str, Any]:
        if self._ctx_cache is not None:
            return self._ctx_cache
        context_used = self.latest_cache_read + self.latest_input
        context_limit = get_context_window_for_model(self.latest_model, observed_used=context_used)
        used_percent = (
            round((context_used / context_limit) * 100.0, 1) if context_limit > 0 else 0.0
        )
        cache_hit_rate = (
            round((self.latest_cache_read / context_used) * 100.0, 1) if context_used > 0 else 0.0
        )
        self._ctx_cache = {
            "model": self.latest_model,
            "context_used_tokens": context_used,
            "context_limit_tokens": context_limit,
            "context_used_percent": min(used_percent, 100.0),
            "cache_hit_rate": cache_hit_rate,
            "cache_read_tokens": self.latest_cache_read,
            "last_input_tokens": self.latest_input,
            "last_output_tokens": self.latest_output,
            "cumulative_total_tokens": self.cumulative_total,
            "cumulative_new_tokens": self.cumulative_new,
            "model_calls": self.model_calls,
            "user_turns": self.user_turns,
        }
        return self._ctx_cache

    def get_modified_files_locked(self) -> list[dict[str, Any]]:
        if self._mod_files_cache is None:
            items = [dict(v) for v in self.mod_files_map.values()]
            items.sort(key=lambda x: x["last_step"], reverse=True)
            self._mod_files_cache = items
        return [dict(x) for x in self._mod_files_cache]

    def get_live_activity_locked(self) -> Optional[dict[str, Any]]:
        if self._act_cache is not None:
            return self._act_cache
        label = self.turn_tool_label or self.turn_focus
        if not label and self.turn_has_thinking:
            label = "正在深度思考方案…"
        if not label:
            return None
        self._act_cache = {
            "label": label,
            "focus": self.turn_focus,
            "tool_name": self.turn_tool_name,
            "step_count": self.turn_tool_count,
            "updated_at": self.turn_latest_ts,
        }
        return self._act_cache

    def get_summary_tuple_locked(self) -> tuple[str, str, str, str]:
        title = (
            self.first_user.splitlines()[0].strip()[:80]
            if self.first_user
            else "(未命名会话)"
        )
        summary = " ".join(self.last_snippet.split())[:160]
        return title, summary, self.created_at, self.updated_at

    def get_unfinished_children_locked(self, max_candidates: int = 6) -> list[dict[str, str]]:
        if not self.subagent_roles:
            return []
        unfinished = [
            {"child_id": cid, **meta}
            for cid, meta in self.subagent_roles.items()
            if cid not in self.replied_ids
        ]
        return unfinished[-max_candidates:]

    def get_referenced_paths_locked(self) -> list[str]:
        """Return deduplicated local file references across both compact & full logs (incremental)."""
        self.sync_compact_locked()
        try:
            st = self.full_path.stat()
        except OSError:
            return list(self.referenced_paths)

        ino = st.st_ino
        size = st.st_size
        if ino != self.refs_full_ino or size < self.refs_full_offset:
            self.refs_full_ino = ino
            self.refs_full_offset = 0

        delta = size - self.refs_full_offset
        if delta > 0:
            try:
                fd = os.open(str(self.full_path), os.O_RDONLY)
                try:
                    chunk = os.pread(fd, delta, self.refs_full_offset)
                finally:
                    os.close(fd)
            except OSError:
                return list(self.referenced_paths)

            pos = 0
            consumed = 0
            clen = len(chunk)
            while pos < clen:
                nl = chunk.find(b"\n", pos)
                if nl == -1:
                    tail_stripped = chunk[pos:].strip()
                    if not tail_stripped:
                        consumed = clen
                        break
                    try:
                        row = loads_bytes(tail_stripped)
                    except ValueError:
                        break
                    if not isinstance(row, dict):
                        break
                    _collect_refs_from_row(row, self.referenced_paths)
                    consumed = clen
                    break

                raw_line = chunk[pos:nl]
                if (
                    b"file://" in raw_line
                    or b'"media"' in raw_line
                    or b'"attachments"' in raw_line
                    or b'"tool_calls"' in raw_line
                ):
                    try:
                        row = loads_bytes(raw_line)
                        if isinstance(row, dict):
                            _collect_refs_from_row(row, self.referenced_paths)
                    except ValueError:
                        _collect_refs_from_text(
                            raw_line.decode("utf-8", errors="ignore"),
                            self.referenced_paths,
                        )
                pos = nl + 1
                consumed = pos
            self.refs_full_offset += consumed

        return list(self.referenced_paths)

    def get_steps_locked(
        self,
        *,
        after_step: int = -1,
        before_step: Optional[int] = None,
        limit: int = 200,
        include_full: bool = False,
        slim: bool = False,
        include_thinking: bool = True,
        include_modified_files: bool = True,
    ) -> dict[str, Any]:
        self.sync_compact_locked()
        if self.total_raw_steps == 0:
            empty_res: dict[str, Any] = {
                "conversation_id": self.conversation_id,
                "steps": [],
                "latest_step_index": after_step,
                "total_raw_steps": 0,
                "context": self.get_context_locked(),
                "live_activity": None,
                "ctx_rev": self.ctx_rev,
                "mod_files_rev": self.mod_files_rev,
                "act_rev": self.act_rev,
                "has_more_before": False,
            }
            if include_modified_files:
                empty_res["modified_files"] = []
            return empty_res

        # Filter indices efficiently (reverse scan handles the common tail query in O(limit);
        # non-monotonic rollback transcripts scan without early break so steps > after_step are never skipped)
        indices = self.step_indices
        steps_compact = self.steps_compact
        deferred_mobile = self.step_deferred_mobile
        n = len(indices)

        def _is_visible(pos: int, sidx: int) -> bool:
            if slim and steps_compact[pos].get("kind") == "tool_result":
                return False
            if pos in deferred_mobile:
                if not include_full:
                    return False
                placeholder = steps_compact[pos]
                return self._hydrate_step_locked(pos, sidx, placeholder) is not placeholder
            return True

        matched_positions: list[int] = []
        has_more_before = False
        if limit > 0:
            for pos in range(n - 1, -1, -1):
                sidx = indices[pos]
                if before_step is not None and sidx >= before_step:
                    continue
                if sidx <= after_step:
                    if self.is_monotonic:
                        break
                    continue
                if not _is_visible(pos, sidx):
                    continue
                if len(matched_positions) >= limit:
                    has_more_before = True
                    break
                matched_positions.append(pos)
            matched_positions.reverse()
        else:
            for pos in range(n):
                sidx = indices[pos]
                if before_step is not None and sidx >= before_step:
                    continue
                if sidx > after_step:
                    if not _is_visible(pos, sidx):
                        continue
                    matched_positions.append(pos)

        out_steps: list[dict[str, Any]] = []
        for pos in matched_positions:
            sidx = indices[pos]
            st_obj = steps_compact[pos]
            if include_full and self._needs_hydration(
                pos, slim=slim, include_thinking=include_thinking
            ):
                st_obj = self._hydrate_step_locked(pos, sidx, st_obj)
            if slim:
                slimmed = _make_slim_step(st_obj, include_thinking=include_thinking)
                if slimmed is not None:
                    out_steps.append(slimmed)
            else:
                out_steps.append(st_obj)

        res: dict[str, Any] = {
            "conversation_id": self.conversation_id,
            "steps": out_steps,
            "latest_step_index": self.latest_step_index,
            "total_raw_steps": self.total_raw_steps,
            "context": self.get_context_locked(),
            "live_activity": self.get_live_activity_locked(),
            "ctx_rev": self.ctx_rev,
            "mod_files_rev": self.mod_files_rev,
            "act_rev": self.act_rev,
            "has_more_before": has_more_before,
        }
        if include_modified_files:
            res["modified_files"] = self.get_modified_files_locked()
        return res

    def get_step_thinking_locked(self, step_index: int) -> Optional[str]:
        self.sync_compact_locked()
        # Prefer latest assistant row matching step_index (safe on rollback duplicate step_index)
        target_pos = -1
        fallback_pos = -1
        for pos in range(len(self.step_indices) - 1, -1, -1):
            if self.step_indices[pos] != step_index or pos in self.step_deferred_mobile:
                continue
            if self.steps_compact[pos].get("kind") == "assistant":
                target_pos = pos
                break
            if fallback_pos < 0:
                fallback_pos = pos
        if target_pos < 0:
            return "" if fallback_pos >= 0 else None
        st_obj = self.steps_compact[target_pos]
        fields = self.step_trunc_fields.get(target_pos) or ()
        if "thinking" in fields:
            st_obj = self._hydrate_step_locked(target_pos, step_index, st_obj)
        return str(st_obj.get("thinking") or "")


class TranscriptTailEngine:
    """Thread-safe bounded LRU cache of incremental per-conversation tail readers."""

    def __init__(self, brain_dir: Path, *, max_entries: int = 32) -> None:
        self.brain_dir = brain_dir
        self.max_entries = max(4, int(max_entries))
        self._lru_lock = threading.Lock()
        self._entries: OrderedDict[str, _ConversationTailState] = OrderedDict()

    def _get_state(self, conversation_id: str) -> _ConversationTailState:
        cid = (conversation_id or "").strip()
        with self._lru_lock:
            state = self._entries.get(cid)
            if state is not None:
                self._entries.move_to_end(cid)
                return state
            state = _ConversationTailState(cid, self.brain_dir)
            self._entries[cid] = state
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
            return state

    def invalidate(self, conversation_id: str) -> None:
        with self._lru_lock:
            self._entries.pop((conversation_id or "").strip(), None)

    def clear(self) -> None:
        with self._lru_lock:
            self._entries.clear()

    def get_steps(
        self,
        conversation_id: str,
        *,
        after_step: int = -1,
        before_step: Optional[int] = None,
        limit: int = 200,
        include_full: bool = False,
        slim: bool = False,
        include_thinking: bool = True,
        include_modified_files: bool = True,
    ) -> dict[str, Any]:
        st = self._get_state(conversation_id)
        with st.lock:
            return st.get_steps_locked(
                after_step=after_step,
                before_step=before_step,
                limit=limit,
                include_full=include_full,
                slim=slim,
                include_thinking=include_thinking,
                include_modified_files=include_modified_files,
            )

    def get_step_thinking(self, conversation_id: str, step_index: int) -> Optional[str]:
        st = self._get_state(conversation_id)
        with st.lock:
            return st.get_step_thinking_locked(step_index)

    def get_index_snapshot(self, conversation_id: str) -> Optional[dict[str, Any]]:
        """Incremental snapshot for SQLite `sync_transcripts` (reuses cached tail state)."""
        st = self._get_state(conversation_id)
        with st.lock:
            mtime_ns, size = st.sync_compact_locked()
            if st.total_raw_steps == 0:
                return None
            title, summary, created_at, updated_at = st.get_summary_tuple_locked()
            return {
                "mtime_ns": mtime_ns,
                "size": size,
                "step_count": st.total_raw_steps,
                "context": st.get_context_locked(),
                "modified_files": st.get_modified_files_locked(),
                "title": title,
                "summary": summary,
                "created_at": created_at,
                "updated_at": updated_at,
                "transcript_path": str(st.compact_path),
            }

    def get_unfinished_spawned_children(
        self, conversation_id: str, *, max_candidates: int = 6
    ) -> list[dict[str, str]]:
        st = self._get_state(conversation_id)
        with st.lock:
            st.sync_compact_locked()
            return st.get_unfinished_children_locked(max_candidates=max_candidates)

    def get_spawned_subagent_roles(self, conversation_id: str) -> dict[str, dict[str, str]]:
        st = self._get_state(conversation_id)
        with st.lock:
            st.sync_compact_locked()
            return dict(st.subagent_roles)

    def get_referenced_paths(self, conversation_id: str) -> list[str]:
        st = self._get_state(conversation_id)
        with st.lock:
            return st.get_referenced_paths_locked()

    def get_latest_assistant_reply(self, conversation_id: str) -> str:
        """Fetch latest non-empty assistant text in O(1) amortized (for Stop hook snippet/prewarm)."""
        st = self._get_state(conversation_id)
        with st.lock:
            st.sync_compact_locked()
            for pos in range(len(st.steps_compact) - 1, -1, -1):
                item = st.steps_compact[pos]
                if item.get("kind") == "assistant":
                    txt = str(item.get("content") or "").strip()
                    if txt:
                        return txt
            return ""
