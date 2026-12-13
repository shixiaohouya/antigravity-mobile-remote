"""Read-only SQLite WAL indexer & transcript mapper for local Codex CLI / Codex Desktop App.

Reads `~/.codex/state_5.sqlite` and `~/.codex/thread_history_1.sqlite` strictly in read-only mode
(`mode=ro`, `PRAGMA query_only=ON`) so it never contends with Codex Desktop App / CLI writes.
Produces structures 100% isomorphic to Antigravity's `ConversationIndexStore` so the FastAPI
gateway, `ConversationStreamHub`, and React PWA can drive both workbenches seamlessly.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import sqlite3
import threading
import time
import tomllib
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.config import Settings
from app.json_fast import loads_bytes
from app.skills import parse_skill_frontmatter

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".svg"}
_ABS_PATH_RE = re.compile(r"(/[^\s`\"'<>()\[\]{}]+(?:\.[A-Za-z0-9]{1,8}))")
_SUBAGENT_SOURCES = {"subagent", "sub_agent", "agent", "collab", "worker"}
_IN_PROGRESS_STALE_SEC = 600  # Avoid ghost green dots from crashed desktop turns


def _sqlite_ro_uri(path: Path) -> str:
    quoted = urllib.parse.quote(str(path), safe="/")
    return f"file:{quoted}?mode=ro"


def _epoch_to_iso(val: Any) -> str:
    """Convert Unix seconds or milliseconds into UTC ISO8601 string."""
    if not val:
        return ""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return ""
    if num <= 0:
        return ""
    # Heuristic: values > 1e11 are milliseconds
    if num > 100_000_000_000:
        num = num / 1000.0
    try:
        return datetime.fromtimestamp(num, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    except (OverflowError, OSError, ValueError):
        return ""


def _cwd_project_id(cwd: str) -> str:
    norm = os.path.normpath(cwd.strip()) if cwd and cwd.strip() else ""
    if not norm:
        return "codex-unassigned"
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]
    return f"codex-cwd-{digest}"


def _derive_thread_title(name: Any, title: Any, first_msg: Any, preview: Any) -> str:
    for candidate in (name, title, preview, first_msg):
        if isinstance(candidate, str):
            cleaned = candidate.strip()
            if cleaned:
                first_line = cleaned.splitlines()[0].strip()
                if first_line:
                    return first_line[:90]
    return "(未命名会话)"


def _normalize_item_status(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in ("inprogress", "in_progress", "running", "pending", "streaming"):
        return "STEP_STATUS_RUNNING"
    if s in ("failed", "error", "declined", "cancelled", "canceled", "interrupted"):
        return "STEP_STATUS_ERROR"
    return "STEP_STATUS_DONE"


def _extract_reasoning_text(item: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("summary", "content"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
        elif isinstance(val, list):
            for entry in val:
                if isinstance(entry, str) and entry.strip():
                    parts.append(entry.strip())
                elif isinstance(entry, dict):
                    txt = entry.get("text") or entry.get("summary") or ""
                    if isinstance(txt, str) and txt.strip():
                        parts.append(txt.strip())
    return "\n\n".join(parts).strip()


def _extract_user_content(item: dict[str, Any]) -> tuple[str, list[str], list[dict[str, Any]]]:
    text_parts: list[str] = []
    media: list[str] = []
    attachments: list[dict[str, Any]] = []
    seen_media: set[str] = set()

    raw_content = item.get("content")
    if isinstance(raw_content, str):
        if raw_content.strip():
            text_parts.append(raw_content.strip())
    elif isinstance(raw_content, list):
        for elem in raw_content:
            if not isinstance(elem, dict):
                continue
            etype = str(elem.get("type") or "").strip()
            if etype == "text":
                txt = str(elem.get("text") or "").strip()
                if txt:
                    text_parts.append(txt)
            elif etype in ("localImage", "local_image", "image"):
                path = str(elem.get("path") or elem.get("url") or "").strip()
                if path and path not in seen_media:
                    seen_media.add(path)
                    media.append(path)
                    fname = Path(path).name or "image.png"
                    mime = mimetypes.guess_type(fname)[0] or "image/png"
                    attachments.append(
                        {
                            "filename": fname,
                            "mime_type": mime,
                            "path": path,
                            "is_image": True,
                        }
                    )
            elif etype in ("localAudio", "local_audio"):
                path = str(elem.get("path") or "").strip()
                if path:
                    fname = Path(path).name or "audio"
                    mime = mimetypes.guess_type(fname)[0] or "audio/mpeg"
                    attachments.append(
                        {
                            "filename": fname,
                            "mime_type": mime,
                            "path": path,
                            "is_image": False,
                        }
                    )
            elif etype == "skill":
                sname = str(elem.get("name") or "").strip()
                if sname:
                    text_parts.append(f"${sname}")

    return "\n".join(text_parts).strip(), media, attachments


def _build_codex_step(
    *,
    step_index: int,
    item_type: str,
    item: dict[str, Any],
    created_at_iso: str,
    model_slug: Optional[str],
    modified_files: dict[str, dict[str, Any]],
    ref_paths: list[str],
) -> Optional[dict[str, Any]]:
    """Convert one Codex `thread_items` payload into a normalized `TranscriptStep`."""
    itype = item_type or str(item.get("type") or "")
    status = _normalize_item_status(item.get("status"))

    if itype == "userMessage":
        text, media, attachments = _extract_user_content(item)
        for p in media:
            if p.startswith("/"):
                ref_paths.append(p)
        if not text and not media and not attachments:
            return None
        step: dict[str, Any] = {
            "step_index": step_index,
            "kind": "user",
            "status": "STEP_STATUS_DONE",
            "created_at": created_at_iso,
            "content": text,
        }
        if media:
            step["media"] = media
        if attachments:
            step["attachments"] = attachments
        return step

    if itype == "agentMessage":
        text = str(item.get("text") or "").strip()
        phase = str(item.get("phase") or "").strip().lower()
        if not text:
            return None
        for m in _ABS_PATH_RE.findall(text):
            if len(m) < 400:
                ref_paths.append(m)
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "COMMENTARY" if phase == "commentary" else "PLANNER_RESPONSE",
            "status": status,
            "created_at": created_at_iso,
            "content": text,
            "model": model_slug,
        }

    if itype == "reasoning":
        thinking = _extract_reasoning_text(item)
        if not thinking:
            return None
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "THINKING",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "thinking": thinking,
            "has_thinking": True,
            "model": model_slug,
        }

    if itype == "commandExecution":
        cmd = str(item.get("command") or "").strip()
        cwd = str(item.get("cwd") or "").strip()
        agg_out = str(item.get("aggregatedOutput") or item.get("output") or "").strip()
        short_cmd = cmd.splitlines()[0][:140] if cmd else "shell command"
        exit_code = item.get("exitCode")
        summary = short_cmd
        if exit_code is not None and exit_code != 0:
            summary = f"{short_cmd} (exit {exit_code})"
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "RUN_COMMAND",
            "status": status,
            "created_at": created_at_iso,
            "content": agg_out[:1200] if agg_out else "",
            "model": model_slug,
            "tool_calls": [
                {
                    "name": "run_command",
                    "summary": summary,
                    "args": {
                        "command": cmd[:600],
                        "cwd": cwd,
                        "status": str(item.get("status") or ""),
                    },
                }
            ],
        }

    if itype == "fileChange":
        changes = item.get("changes") or []
        names: list[str] = []
        if isinstance(changes, list):
            for ch in changes:
                if not isinstance(ch, dict):
                    continue
                fpath = str(ch.get("path") or "").strip()
                if not fpath:
                    continue
                fname = Path(fpath).name or fpath
                names.append(fname)
                ref_paths.append(fpath)
                prev = modified_files.get(fpath)
                if prev is None:
                    modified_files[fpath] = {
                        "path": fpath,
                        "name": fname,
                        "edit_count": 1,
                        "last_step": step_index,
                        "last_tool": "fileChange",
                        "updated_at": created_at_iso,
                    }
                else:
                    prev["edit_count"] = int(prev["edit_count"]) + 1
                    prev["last_step"] = step_index
                    prev["updated_at"] = created_at_iso or prev["updated_at"]
        summary = ", ".join(names[:4]) + (f" +{len(names) - 4}" if len(names) > 4 else "")
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "EDIT",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "model": model_slug,
            "tool_calls": [
                {
                    "name": "file_change",
                    "summary": summary or "file change",
                    "args": {"files": names[:12]},
                }
            ],
        }

    if itype == "mcpToolCall":
        server = str(item.get("server") or "").strip()
        tool = str(item.get("tool") or "").strip()
        full_name = f"{server}.{tool}" if server and tool else (tool or server or "mcp_tool")
        args = item.get("arguments")
        summary = full_name
        if isinstance(args, dict) and args:
            first_k = next(iter(args.keys()))
            first_v = str(args[first_k])[:60]
            summary = f"{full_name} ({first_k}={first_v})"
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "MCP",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "model": model_slug,
            "tool_calls": [
                {
                    "name": full_name,
                    "summary": summary,
                    "args": args if isinstance(args, dict) else {},
                }
            ],
        }

    if itype == "webSearch":
        query = str(item.get("query") or "").strip()
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        url = str(action.get("url") or "").strip()
        summary = query or url or "web search"
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "SEARCH",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "model": model_slug,
            "tool_calls": [
                {
                    "name": "web_search",
                    "summary": summary[:160],
                    "args": {"query": query, "url": url},
                }
            ],
        }

    if itype == "plan":
        text = str(item.get("text") or "").strip()
        if not text:
            return None
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "PLAN",
            "status": status,
            "created_at": created_at_iso,
            "content": text,
            "model": model_slug,
        }

    if itype in ("imageView", "imageGeneration"):
        path = str(item.get("savedPath") or item.get("path") or "").strip()
        prompt = str(item.get("revisedPrompt") or "").strip()
        media = [path] if path else []
        if path and path.startswith("/"):
            ref_paths.append(path)
        if not media and not prompt:
            return None
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "IMAGE",
            "status": status,
            "created_at": created_at_iso,
            "content": prompt[:240] if itype == "imageGeneration" and prompt else "",
            "media": media,
            "model": model_slug,
            "tool_calls": [
                {
                    "name": itype,
                    "summary": Path(path).name if path else itype,
                }
            ],
        }

    if itype in ("subAgentActivity", "collabAgentToolCall"):
        agent_path = str(item.get("agentPath") or item.get("tool") or "subagent").strip()
        kind = str(item.get("kind") or item.get("status") or "").strip()
        summary = f"{agent_path} ({kind})" if kind else agent_path
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "SUBAGENT",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "model": model_slug,
            "tool_calls": [{"name": "subagent", "summary": summary[:140]}],
        }

    if itype == "dynamicToolCall":
        ns = str(item.get("namespace") or "").strip()
        tool = str(item.get("tool") or "").strip()
        name = f"{ns}.{tool}" if ns and tool else (tool or "tool")
        return {
            "step_index": step_index,
            "kind": "assistant",
            "subtype": "TOOL",
            "status": status,
            "created_at": created_at_iso,
            "content": "",
            "model": model_slug,
            "tool_calls": [{"name": name, "summary": name}],
        }

    if itype == "contextCompaction":
        return {
            "step_index": step_index,
            "kind": "system",
            "subtype": "COMPACT",
            "status": "STEP_STATUS_DONE",
            "created_at": created_at_iso,
            "content": "上下文已压缩",
        }

    return None


def _read_rollout_tail_usage(rollout_path: Optional[Path]) -> Optional[dict[str, Any]]:
    """O(1) read of last 96KB of a Codex rollout JSONL to extract exact last_token_usage."""
    if not rollout_path or not rollout_path.is_file():
        return None
    try:
        size = rollout_path.stat().st_size
        if size <= 0:
            return None
        with rollout_path.open("rb") as fh:
            if size > 98304:
                fh.seek(size - 98304)
            tail = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return None

    for line in reversed(tail.splitlines()):
        if "token_count" not in line:
            continue
        try:
            obj = loads_bytes(line.encode("utf-8"))
        except Exception:
            continue
        payload = obj.get("payload") if isinstance(obj, dict) else None
        if not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        info = payload.get("info")
        if not isinstance(info, dict):
            continue
        last_u = info.get("last_token_usage") or {}
        tot_u = info.get("total_token_usage") or {}
        if not isinstance(last_u, dict):
            continue
        last_in = int(last_u.get("input_tokens") or 0)
        cached_in = int(last_u.get("cached_input_tokens") or 0)
        last_out = int(last_u.get("output_tokens") or 0)
        tot_all = int(tot_u.get("total_tokens") or 0) if isinstance(tot_u, dict) else 0
        ctx_win = int(info.get("model_context_window") or 0)
        if last_in > 0 or tot_all > 0:
            return {
                "context_used_tokens": last_in,
                "cache_read_tokens": cached_in,
                "cache_hit_rate": round((cached_in / last_in) * 100.0, 1) if last_in > 0 else 0.0,
                "last_input_tokens": last_in,
                "last_output_tokens": last_out,
                "cumulative_total_tokens": tot_all,
                "context_limit_tokens": ctx_win,
            }
    return None


def _derive_codex_live_activity(steps: list[dict[str, Any]], run_state: str) -> Optional[dict[str, Any]]:
    if run_state not in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"):
        return None
    if not steps:
        return {
            "label": "正在思考...",
            "focus": "",
            "tool_name": "",
            "step_count": 0,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }
    last = steps[-1]
    subtype = str(last.get("subtype") or "")
    tcs = last.get("tool_calls") or []
    tool_name = str(tcs[-1].get("name") or "") if tcs else ""
    focus = str(tcs[-1].get("summary") or "") if tcs else ""
    if subtype == "THINKING":
        label = "正在深度思考..."
    elif subtype == "RUN_COMMAND":
        label = "正在执行命令..."
    elif subtype == "EDIT":
        label = "正在修改文件..."
    elif subtype == "SEARCH":
        label = "正在检索资料..."
    elif subtype == "MCP":
        label = f"正在调用 {tool_name or 'MCP'}..."
    elif subtype == "SUBAGENT":
        label = "正在协作子代理..."
    elif last.get("kind") == "assistant" and last.get("content"):
        label = "正在生成回复..."
    else:
        label = "正在处理..."
    return {
        "label": label,
        "focus": focus[:120],
        "tool_name": tool_name,
        "step_count": len(steps),
        "updated_at": str(last.get("created_at") or ""),
    }


class CodexStoreReader:
    """Strictly read-only SQLite + config/models/skills reader for local Codex CLI & Desktop App."""

    def __init__(
        self,
        settings: Settings,
        *,
        live_state_provider: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
    ) -> None:
        self.settings = settings
        self.codex_home = settings.codex_home
        self.state_db_path = self.codex_home / "state_5.sqlite"
        self.history_db_path = self.codex_home / "thread_history_1.sqlite"
        self.models_cache_path = self.codex_home / "models_cache.json"
        self.config_toml_path = self.codex_home / "config.toml"
        self._live_state_provider = live_state_provider

        self._lock = threading.RLock()
        self._revision: int = 1
        self._last_disk_sig: tuple[Any, ...] = ()
        self._models_cache: Optional[tuple[tuple[int, int], list[dict[str, Any]]]] = None
        self._config_cache: Optional[tuple[tuple[int, int], dict[str, Any]]] = None
        self._steps_cache: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
        self._max_steps_cache = 24
        self._local_overrides: dict[str, dict[str, Any]] = {}
        self._skills_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def bind_live_provider(self, provider: Callable[[str], Optional[dict[str, Any]]]) -> None:
        self._live_state_provider = provider

    @property
    def available(self) -> bool:
        return self.state_db_path.is_file()

    def _disk_signature(self) -> tuple[Any, ...]:
        parts: list[Any] = []
        for p in (
            self.state_db_path,
            Path(f"{self.state_db_path}-wal"),
            self.history_db_path,
            Path(f"{self.history_db_path}-wal"),
        ):
            try:
                st = p.stat()
                parts.append((st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((0, 0))
        return tuple(parts)

    @property
    def revision(self) -> int:
        sig = self._disk_signature()
        with self._lock:
            if sig != self._last_disk_sig:
                self._last_disk_sig = sig
                self._revision += 1
            return self._revision

    def bump_revision(self) -> None:
        with self._lock:
            self._revision += 1

    def set_local_override(self, thread_id: str, **fields: Any) -> None:
        with self._lock:
            cur = self._local_overrides.setdefault(thread_id, {})
            for k, v in fields.items():
                if v is not None:
                    cur[k] = v
            self._revision += 1

    def clear_thread_cache(self, thread_id: str) -> None:
        with self._lock:
            self._steps_cache.pop(thread_id, None)
            self._revision += 1

    def _open_ro(self, path: Path) -> Optional[sqlite3.Connection]:
        if not path.is_file():
            return None
        try:
            conn = sqlite3.connect(_sqlite_ro_uri(path), uri=True, timeout=3.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON;")
            conn.execute("PRAGMA busy_timeout=3000;")
            return conn
        except sqlite3.Error:
            return None

    # ---------- Config, Models & Skills ----------

    def read_user_config(self) -> dict[str, Any]:
        try:
            st = self.config_toml_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        with self._lock:
            if self._config_cache is not None and self._config_cache[0] == sig:
                return dict(self._config_cache[1])
        try:
            raw = self.config_toml_path.read_bytes()
            parsed = tomllib.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            parsed = {}
        out = {
            "model": str(parsed.get("model") or "").strip(),
            "model_reasoning_effort": str(parsed.get("model_reasoning_effort") or "medium").strip(),
            "approval_policy": str(parsed.get("approval_policy") or "on-request").strip(),
            "sandbox_mode": str(parsed.get("sandbox_mode") or "workspace-write").strip(),
        }
        with self._lock:
            self._config_cache = (sig, out)
        return dict(out)

    def list_models_from_cache(self) -> list[dict[str, Any]]:
        try:
            st = self.models_cache_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        with self._lock:
            if self._models_cache is not None and self._models_cache[0] == sig:
                return [dict(m) for m in self._models_cache[1]]

        models: list[dict[str, Any]] = []
        try:
            data = loads_bytes(self.models_cache_path.read_bytes())
            raw_list = data.get("models") if isinstance(data, dict) else []
            if isinstance(raw_list, list):
                for m in raw_list:
                    if not isinstance(m, dict):
                        continue
                    slug = str(m.get("slug") or "").strip()
                    if not slug:
                        continue
                    vis = str(m.get("visibility") or "list").strip().lower()
                    if vis == "hide":
                        continue
                    efforts = [
                        str(x.get("effort") or "").strip()
                        for x in (m.get("supported_reasoning_levels") or [])
                        if isinstance(x, dict) and str(x.get("effort") or "").strip()
                    ]
                    models.append(
                        {
                            "id": slug,
                            "label": str(m.get("display_name") or slug).strip(),
                            "engine": "codex",
                            "default_effort": str(m.get("default_reasoning_level") or "medium").strip(),
                            "supported_efforts": efforts or ["low", "medium", "high"],
                            "context_window": int(m.get("context_window") or 272_000),
                            "description": str(m.get("description") or "").strip()[:160],
                        }
                    )
        except Exception:
            models = []

        if not models:
            cfg = self.read_user_config()
            default_model = cfg.get("model") or "gpt-6.3-astra"
            models = [
                {
                    "id": default_model,
                    "label": default_model,
                    "engine": "codex",
                    "default_effort": cfg.get("model_reasoning_effort") or "medium",
                    "supported_efforts": ["low", "medium", "high", "xhigh"],
                    "context_window": 272_000,
                }
            ]

        with self._lock:
            self._models_cache = (sig, models)
        return [dict(m) for m in models]

    def get_context_window(self, model_slug: Optional[str], observed_used: int = 0) -> int:
        slug = (model_slug or "").strip().lower()
        base = 272_000
        if slug:
            for m in self.list_models_from_cache():
                if str(m.get("id") or "").lower() == slug:
                    base = int(m.get("context_window") or base)
                    break
        if observed_used > base:
            if observed_used <= 500_000:
                return 500_000
            if observed_used <= 1_000_000:
                return 1_000_000
            return 2_000_000
        return base

    def list_skills(
        self,
        *,
        project_folder: Optional[str] = None,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        cache_key = (project_folder or "").strip()
        now = time.time()
        if not force_refresh:
            with self._lock:
                entry = self._skills_cache.get(cache_key)
            if entry is not None and (now - entry[0]) < 15.0:
                return entry[1]

        def _scan(base_dir: Path, scope: str, scope_label: str, plugin_name: str = "") -> list[dict[str, Any]]:
            if not base_dir.is_dir():
                return []
            out: list[dict[str, Any]] = []
            try:
                children = sorted(base_dir.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                return []
            for child in children:
                if child.name.startswith("."):
                    continue
                skill_md = child / "SKILL.md"
                if not skill_md.is_file():
                    continue
                meta = parse_skill_frontmatter(skill_md)
                name = str(meta.get("name") or child.name).strip()
                if not name:
                    continue
                out.append(
                    {
                        "name": name,
                        "description": str(meta.get("description") or "").strip()[:260],
                        "scope": scope,
                        "scope_label": scope_label,
                        "plugin_name": plugin_name,
                        "slash_command": f"${name}",
                        "manual_only": str(meta.get("disable-model-invocation", "")).lower() == "true",
                        "engine": "codex",
                        "path": str(skill_md),
                    }
                )
            return out

        collected: list[dict[str, Any]] = []
        proj_path = Path(cache_key).expanduser() if cache_key else None
        if proj_path and proj_path.is_dir():
            collected.extend(_scan(proj_path / ".codex" / "skills", "workspace", "当前项目"))
            collected.extend(_scan(proj_path / ".agents" / "skills", "workspace", "当前项目"))

        collected.extend(_scan(self.codex_home / "skills", "user", "Codex技能"))
        plugins_dir = self.codex_home / "plugins"
        if plugins_dir.is_dir():
            try:
                for plug in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
                    if not plug.is_dir() or plug.name.startswith(".") or plug.name == "cache":
                        continue
                    collected.extend(_scan(plug / "skills", "plugin", "Codex插件", plug.name))
            except OSError:
                pass

        deduped: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in collected:
            nm = item["name"]
            if nm in seen:
                continue
            seen.add(nm)
            deduped.append(item)

        with self._lock:
            self._skills_cache[cache_key] = (now, deduped)
        return deduped

    # ---------- Projects & Conversations ----------

    def has_conversation(self, conversation_id: str) -> bool:
        cid = (conversation_id or "").strip()
        if not cid:
            return False
        if self._live_state_provider is not None:
            live = self._live_state_provider(cid)
            if live is not None:
                return True
        conn = self._open_ro(self.state_db_path)
        if conn is None:
            return False
        try:
            row = conn.execute("SELECT 1 FROM threads WHERE id = ? LIMIT 1", (cid,)).fetchone()
            return row is not None
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def _load_projects_map(self, conn: sqlite3.Connection) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """Return (projects_by_id, root_path_to_project_id)."""
        projects: dict[str, dict[str, Any]] = {}
        root_to_pid: dict[str, str] = {}
        try:
            rows = conn.execute(
                """
                SELECT p.id, p.name, p.updated_at_ms, pr.path
                FROM projects p
                LEFT JOIN project_roots pr ON p.id = pr.project_id
                ORDER BY p.position ASC, pr.position ASC
                """
            ).fetchall()
        except sqlite3.Error:
            return projects, root_to_pid

        for r in rows:
            pid = str(r["id"] or "").strip()
            if not pid:
                continue
            entry = projects.get(pid)
            if entry is None:
                entry = {
                    "id": pid,
                    "name": str(r["name"] or "").strip() or "(未命名项目)",
                    "primary_folder": "",
                    "folders": [],
                    "conversation_count": 0,
                    "last_active_at": _epoch_to_iso(r["updated_at_ms"]),
                    "engine": "codex",
                }
                projects[pid] = entry
            path = str(r["path"] or "").strip()
            if path:
                norm = os.path.normpath(path)
                if norm not in entry["folders"]:
                    entry["folders"].append(norm)
                if not entry["primary_folder"]:
                    entry["primary_folder"] = norm
                root_to_pid[norm] = pid
        return projects, root_to_pid

    def _get_in_progress_thread_ids(self) -> set[str]:
        conn = self._open_ro(self.history_db_path)
        if conn is None:
            return set()
        try:
            rows = conn.execute(
                """
                SELECT DISTINCT thread_id
                FROM thread_turns
                WHERE status = 'inProgress'
                """
            ).fetchall()
            return {str(r["thread_id"]) for r in rows if r["thread_id"]}
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def _is_top_level_row(self, row: sqlite3.Row) -> bool:
        keys = row.keys()
        if "attached_thread_parent_id" in keys and row["attached_thread_parent_id"]:
            return False
        role = str(row["agent_role"] or "").strip().lower() if "agent_role" in keys else ""
        if role:
            return False
        src = str(row["source"] or "").strip().lower() if "source" in keys else ""
        if src in _SUBAGENT_SOURCES:
            return False
        return True

    def _resolve_project_for_thread(
        self,
        row: sqlite3.Row,
        projects: dict[str, dict[str, Any]],
        root_to_pid: dict[str, str],
    ) -> tuple[str, str, str]:
        """Resolve (project_id, project_name, primary_folder) for a Codex thread row."""
        keys = row.keys()
        pid = str(row["project_id"] or "").strip() if "project_id" in keys else ""
        cwd = str(row["cwd"] or "").strip() if "cwd" in keys else ""
        norm_cwd = os.path.normpath(cwd) if cwd else ""

        if pid and pid in projects:
            p = projects[pid]
            return pid, p["name"], p["primary_folder"] or norm_cwd

        if norm_cwd:
            # Exact or prefix match against registered Codex projects
            if norm_cwd in root_to_pid:
                matched_pid = root_to_pid[norm_cwd]
                p = projects[matched_pid]
                return matched_pid, p["name"], p["primary_folder"] or norm_cwd
            best_root = ""
            best_pid = ""
            for rpath, rpid in root_to_pid.items():
                if norm_cwd.startswith(rpath.rstrip("/") + "/") and len(rpath) > len(best_root):
                    best_root = rpath
                    best_pid = rpid
            if best_pid:
                p = projects[best_pid]
                return best_pid, p["name"], p["primary_folder"] or norm_cwd

            # Synthetic project keyed by normalized cwd
            syn_pid = _cwd_project_id(norm_cwd)
            if syn_pid not in projects:
                name = Path(norm_cwd).name or norm_cwd
                projects[syn_pid] = {
                    "id": syn_pid,
                    "name": name,
                    "primary_folder": norm_cwd,
                    "folders": [norm_cwd],
                    "conversation_count": 0,
                    "last_active_at": "",
                    "engine": "codex",
                }
            return syn_pid, projects[syn_pid]["name"], norm_cwd

        if "codex-unassigned" not in projects:
            projects["codex-unassigned"] = {
                "id": "codex-unassigned",
                "name": "未分配项目",
                "primary_folder": "",
                "folders": [],
                "conversation_count": 0,
                "last_active_at": "",
                "engine": "codex",
            }
        return "codex-unassigned", "未分配项目", ""

    def _row_to_conv_dict(
        self,
        row: sqlite3.Row,
        *,
        project_id: str,
        project_name: str,
        in_progress_ids: set[str],
        slim: bool = False,
    ) -> dict[str, Any]:
        cid = str(row["id"])
        keys = row.keys()
        now_sec = time.time()
        raw_updated = row["updated_at_ms"] if ("updated_at_ms" in keys and row["updated_at_ms"]) else row["updated_at"]
        raw_created = row["created_at_ms"] if ("created_at_ms" in keys and row["created_at_ms"]) else row["created_at"]
        updated_sec = (float(raw_updated) / 1000.0) if (raw_updated and float(raw_updated) > 1e11) else float(raw_updated or 0)
        updated_iso = _epoch_to_iso(raw_updated)
        created_iso = _epoch_to_iso(raw_created) or updated_iso

        run_state = "RUN_STATE_IDLE"
        if cid in in_progress_ids and (now_sec - updated_sec) <= _IN_PROGRESS_STALE_SEC:
            run_state = "RUN_STATE_RUNNING"

        live_info = self._live_state_provider(cid) if self._live_state_provider is not None else None
        if live_info and live_info.get("run_state"):
            run_state = str(live_info["run_state"])

        with self._lock:
            ov = dict(self._local_overrides.get(cid) or {})

        title = str(
            ov.get("title")
            or _derive_thread_title(
                row["name"] if "name" in keys else None,
                row["title"] if "title" in keys else None,
                row["first_user_message"] if "first_user_message" in keys else None,
                row["preview"] if "preview" in keys else None,
            )
        )
        summary = str((row["preview"] if "preview" in keys else "") or "")[:160]
        model = str(ov.get("model") or (row["model"] if "model" in keys else "") or "")
        effort = str(ov.get("reasoning_effort") or (row["reasoning_effort"] if "reasoning_effort" in keys else "") or "")
        approval_mode = str(ov.get("approval_mode") or (row["approval_mode"] if "approval_mode" in keys else "") or "")
        pinned = bool(ov["pinned"]) if "pinned" in ov else bool(row["is_pinned"] if "is_pinned" in keys else 0)
        starred = bool(ov.get("starred", False))
        archived = bool(ov["archived"]) if "archived" in ov else bool(row["archived"] if "archived" in keys else 0)
        tokens_used = int(row["tokens_used"] or 0) if "tokens_used" in keys else 0
        ctx_used_exact = int(live_info["context_used_tokens"]) if (live_info and isinstance(live_info.get("context_used_tokens"), int)) else 0
        ctx_limit = self.get_context_window(model, observed_used=ctx_used_exact)
        # Note: threads.tokens_used is cumulative across turns; only show window % when exact or <= window
        window_tokens = ctx_used_exact if ctx_used_exact > 0 else (tokens_used if tokens_used <= ctx_limit else 0)
        ctx_pct = round(min(100.0, (window_tokens / ctx_limit) * 100.0), 1) if ctx_limit > 0 and window_tokens > 0 else 0.0

        item: dict[str, Any] = {
            "id": cid,
            "engine": "codex",
            "project_id": project_id,
            "project_name": project_name,
            "title": title,
            "summary": summary,
            "run_state": run_state,
            "model": model,
            "reasoning_effort": effort,
            "approval_mode": approval_mode,
            "cwd": str(row["cwd"] or "") if "cwd" in keys else "",
            "created_at": created_iso,
            "updated_at": updated_iso,
            "step_count": 0,
            "context_used_percent": ctx_pct,
            "pinned": pinned,
            "starred": starred,
            "archived": archived,
            "tags": [],
            "parent_conversation_id": "",
        }
        if not slim:
            item["context"] = {
                "model": model or None,
                "context_used_tokens": tokens_used,
                "context_limit_tokens": ctx_limit,
                "context_used_percent": ctx_pct,
                "cache_hit_rate": 0.0,
                "cache_read_tokens": 0,
                "last_input_tokens": tokens_used,
                "last_output_tokens": 0,
                "cumulative_total_tokens": tokens_used,
                "cumulative_new_tokens": tokens_used,
                "model_calls": 0,
                "user_turns": 0,
            }
            item["modified_files"] = []
        return item

    def _load_all_snapshot(
        self,
        *,
        include_archived: bool = False,
        slim: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Load (projects, top_level_conversations) in one consistent read pass."""
        conn = self._open_ro(self.state_db_path)
        if conn is None:
            return [], []
        in_progress_ids = self._get_in_progress_thread_ids()
        try:
            projects, root_to_pid = self._load_projects_map(conn)
            where = "" if include_archived else "WHERE archived = 0"
            rows = conn.execute(
                f"""
                SELECT *
                FROM threads
                {where}
                ORDER BY is_pinned DESC,
                         COALESCE(updated_at_ms, updated_at * 1000) DESC
                """
            ).fetchall()
            convs: list[dict[str, Any]] = []
            for r in rows:
                if not self._is_top_level_row(r):
                    continue
                pid, pname, _folder = self._resolve_project_for_thread(r, projects, root_to_pid)
                conv = self._row_to_conv_dict(
                    r,
                    project_id=pid,
                    project_name=pname,
                    in_progress_ids=in_progress_ids,
                    slim=slim,
                )
                if not include_archived and conv["archived"]:
                    continue
                convs.append(conv)
                if not conv["archived"]:
                    proj = projects[pid]
                    proj["conversation_count"] = int(proj["conversation_count"]) + 1
                    if conv["updated_at"] > str(proj.get("last_active_at") or ""):
                        proj["last_active_at"] = conv["updated_at"]

            # Keep projects with active conversations OR registered desktop projects
            proj_list = [
                p for p in projects.values()
                if p["conversation_count"] > 0 or not p["id"].startswith("codex-cwd-")
            ]
            proj_list.sort(
                key=lambda p: (
                    1 if p["conversation_count"] > 0 else 0,
                    str(p.get("last_active_at") or ""),
                    str(p.get("name") or "").lower(),
                ),
                reverse=True,
            )
            return proj_list, convs
        except sqlite3.Error:
            return [], []
        finally:
            conn.close()

    def get_counts(self) -> dict[str, int]:
        projs, convs = self._load_all_snapshot(include_archived=False, slim=True)
        return {"conversations": len(convs), "projects": len(projs)}

    def list_projects(self) -> list[dict[str, Any]]:
        projs, _ = self._load_all_snapshot(include_archived=False, slim=True)
        return projs

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        for p in self.list_projects():
            if p["id"] == project_id:
                return p
        return None

    def get_conversation(self, conversation_id: str) -> Optional[dict[str, Any]]:
        cid = (conversation_id or "").strip()
        if not cid:
            return None
        conn = self._open_ro(self.state_db_path)
        if conn is None:
            return None
        in_progress_ids = self._get_in_progress_thread_ids()
        try:
            projects, root_to_pid = self._load_projects_map(conn)
            r = conn.execute("SELECT * FROM threads WHERE id = ? LIMIT 1", (cid,)).fetchone()
            if r is None:
                return None
            pid, pname, _folder = self._resolve_project_for_thread(r, projects, root_to_pid)
            return self._row_to_conv_dict(
                r,
                project_id=pid,
                project_name=pname,
                in_progress_ids=in_progress_ids,
                slim=False,
            )
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def get_thread_rollout_path(self, conversation_id: str) -> Optional[Path]:
        conn = self._open_ro(self.state_db_path)
        if conn is None:
            return None
        try:
            r = conn.execute(
                "SELECT rollout_path FROM threads WHERE id = ? LIMIT 1", (conversation_id,)
            ).fetchone()
            if r and r["rollout_path"]:
                return Path(str(r["rollout_path"]))
            return None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def list_conversations(
        self,
        *,
        project_id: Optional[str] = None,
        query: Optional[str] = None,
        run_state: Optional[str] = None,
        include_archived: bool = False,
        slim: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        _, convs = self._load_all_snapshot(include_archived=include_archived, slim=slim)
        q = (query or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for c in convs:
            if project_id and c["project_id"] != project_id:
                continue
            if run_state and c["run_state"] != run_state:
                continue
            if q:
                hay = f"{c['title']} {c['summary']} {c['project_name']} {c.get('cwd', '')}".lower()
                if q not in hay:
                    continue
            filtered.append(c)
        return filtered[offset : offset + limit]

    def list_grouped_by_project(
        self,
        *,
        per_project: int = 3,
        query: Optional[str] = None,
        slim: bool = False,
    ) -> list[dict[str, Any]]:
        projs, convs = self._load_all_snapshot(include_archived=False, slim=slim)
        q = (query or "").strip().lower()
        by_pid: dict[str, list[dict[str, Any]]] = {}
        for c in convs:
            if q:
                hay = f"{c['title']} {c['summary']} {c['project_name']} {c.get('cwd', '')}".lower()
                if q not in hay:
                    continue
            by_pid.setdefault(c["project_id"], []).append(c)

        groups: list[dict[str, Any]] = []
        for p in projs:
            pid = p["id"]
            c_list = by_pid.get(pid) or []
            if not c_list:
                continue
            running_cnt = sum(
                1 for c in c_list if c["run_state"] in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
            )
            groups.append(
                {
                    "project_id": pid,
                    "project_name": p["name"],
                    "primary_folder": p["primary_folder"],
                    "total_count": len(c_list),
                    "running_count": running_cnt,
                    "last_active_at": c_list[0]["updated_at"] or p["last_active_at"],
                    "has_more": len(c_list) > per_project,
                    "conversations": c_list[:per_project],
                }
            )
        groups.sort(
            key=lambda g: (1 if g["running_count"] > 0 else 0, str(g["last_active_at"] or "")),
            reverse=True,
        )
        return groups

    def get_bootstrap_data(
        self,
        *,
        limit: int = 100,
        per_project: int = 3,
        query: Optional[str] = None,
    ) -> dict[str, Any]:
        projs, all_convs = self._load_all_snapshot(include_archived=False, slim=True)
        q = (query or "").strip().lower()
        if q:
            filtered = [
                c for c in all_convs
                if q in f"{c['title']} {c['summary']} {c['project_name']} {c.get('cwd', '')}".lower()
            ]
        else:
            filtered = all_convs

        recent = filtered[:limit]
        by_pid: dict[str, list[dict[str, Any]]] = {}
        for c in filtered:
            by_pid.setdefault(c["project_id"], []).append(c)

        uniq: dict[str, dict[str, Any]] = {c["id"]: c for c in recent}
        compact_groups: list[dict[str, Any]] = []
        for p in projs:
            c_list = by_pid.get(p["id"]) or []
            if not c_list:
                continue
            slice_items = c_list[:per_project]
            ids: list[str] = []
            for c in slice_items:
                uniq.setdefault(c["id"], c)
                ids.append(c["id"])
            running_cnt = sum(
                1 for c in c_list if c["run_state"] in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
            )
            compact_groups.append(
                {
                    "project_id": p["id"],
                    "project_name": p["name"],
                    "primary_folder": p["primary_folder"],
                    "total_count": len(c_list),
                    "running_count": running_cnt,
                    "last_active_at": c_list[0]["updated_at"] or p["last_active_at"],
                    "has_more": len(c_list) > per_project,
                    "conversation_ids": ids,
                }
            )
        compact_groups.sort(
            key=lambda g: (1 if g["running_count"] > 0 else 0, str(g["last_active_at"] or "")),
            reverse=True,
        )
        return {
            "engine": "codex",
            "revision": self.revision,
            "projects": projs,
            "conversations": list(uniq.values()),
            "recent_ids": [c["id"] for c in recent],
            "groups": compact_groups,
            "counts": {"conversations": len(all_convs), "projects": len(projs)},
        }

    # ---------- Structured Steps & Context ----------

    def _load_thread_steps_full(self, conversation_id: str) -> dict[str, Any]:
        conv = self.get_conversation(conversation_id)
        model_slug = (conv or {}).get("model") or None
        tokens_used = int(((conv or {}).get("context") or {}).get("context_used_tokens") or 0)
        run_state = str((conv or {}).get("run_state") or "RUN_STATE_IDLE")

        live_info = (
            self._live_state_provider(conversation_id)
            if self._live_state_provider is not None
            else None
        )
        overlay_rev = int((live_info or {}).get("rev") or 0)
        if live_info and live_info.get("run_state"):
            run_state = str(live_info["run_state"])
        if live_info and isinstance(live_info.get("context_used_tokens"), int):
            tokens_used = max(tokens_used, int(live_info["context_used_tokens"]))

        conn = self._open_ro(self.history_db_path)
        db_sig: tuple[Any, ...] = (0, 0, 0)
        rows: list[sqlite3.Row] = []
        turn_count = 0
        if conn is not None:
            try:
                agg = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt,
                           COALESCE(MAX(rollout_ordinal), -1) AS max_ord,
                           COALESCE(MAX(updated_at_ordinal), 0) AS max_upd
                    FROM thread_items
                    WHERE thread_id = ?
                    """,
                    (conversation_id,),
                ).fetchone()
                if agg is not None:
                    db_sig = (int(agg["cnt"]), int(agg["max_ord"]), int(agg["max_upd"]))
                cache_sig = (db_sig, overlay_rev, run_state, tokens_used)
                with self._lock:
                    cached = self._steps_cache.get(conversation_id)
                    if cached is not None and cached[0] == cache_sig:
                        return cached[1]
                rows = conn.execute(
                    """
                    SELECT item_id, rollout_ordinal, created_at_ms, item_type, item_json
                    FROM thread_items
                    WHERE thread_id = ?
                    ORDER BY rollout_ordinal ASC
                    """,
                    (conversation_id,),
                ).fetchall()
                trow = conn.execute(
                    "SELECT COUNT(*) AS tc FROM thread_turns WHERE thread_id = ?",
                    (conversation_id,),
                ).fetchone()
                turn_count = int(trow["tc"]) if trow else 0
            except sqlite3.Error:
                rows = []
            finally:
                conn.close()
        else:
            cache_sig = (db_sig, overlay_rev, run_state, tokens_used)
            with self._lock:
                cached = self._steps_cache.get(conversation_id)
                if cached is not None and cached[0] == cache_sig:
                    return cached[1]

        steps: list[dict[str, Any]] = []
        thinking_by_idx: dict[int, str] = {}
        modified_files_map: dict[str, dict[str, Any]] = {}
        ref_paths: list[str] = []
        seen_item_ids: set[str] = set()
        max_ord = -1

        for r in rows:
            item_id = str(r["item_id"] or "")
            ord_idx = int(r["rollout_ordinal"])
            if ord_idx > max_ord:
                max_ord = ord_idx
            seen_item_ids.add(item_id)
            try:
                item = loads_bytes(str(r["item_json"]).encode("utf-8"))
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            step = _build_codex_step(
                step_index=ord_idx,
                item_type=str(r["item_type"] or ""),
                item=item,
                created_at_iso=_epoch_to_iso(r["created_at_ms"]),
                model_slug=model_slug,
                modified_files=modified_files_map,
                ref_paths=ref_paths,
            )
            if step is not None:
                if step.get("thinking"):
                    thinking_by_idx[ord_idx] = str(step["thinking"])
                steps.append(step)

        # Merge live streaming overlay items from CodexBridge (not yet persisted to SQLite)
        draft_items = (live_info or {}).get("draft_items") or []
        next_draft_idx = max_ord + 1
        for ditem in draft_items:
            if not isinstance(ditem, dict):
                continue
            did = str(ditem.get("id") or "")
            if did and did in seen_item_ids:
                continue
            ord_idx = next_draft_idx
            next_draft_idx += 1
            step = _build_codex_step(
                step_index=ord_idx,
                item_type=str(ditem.get("type") or ""),
                item=ditem,
                created_at_iso=str(ditem.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")),
                model_slug=model_slug,
                modified_files=modified_files_map,
                ref_paths=ref_paths,
            )
            if step is not None:
                if step.get("thinking"):
                    thinking_by_idx[ord_idx] = str(step["thinking"])
                steps.append(step)

        latest_idx = steps[-1]["step_index"] if steps else max_ord
        rollout_usage = _read_rollout_tail_usage(self.get_thread_rollout_path(conversation_id))
        cum_tokens = tokens_used
        ctx_used = 0
        cache_read = 0
        cache_rate = 0.0
        last_in = 0
        last_out = 0
        explicit_limit = 0
        if rollout_usage:
            ctx_used = int(rollout_usage["context_used_tokens"])
            cache_read = int(rollout_usage["cache_read_tokens"])
            cache_rate = float(rollout_usage["cache_hit_rate"])
            last_in = int(rollout_usage["last_input_tokens"])
            last_out = int(rollout_usage["last_output_tokens"])
            cum_tokens = max(cum_tokens, int(rollout_usage["cumulative_total_tokens"]))
            explicit_limit = int(rollout_usage["context_limit_tokens"])
        if live_info and isinstance(live_info.get("context_used_tokens"), int) and live_info["context_used_tokens"] > 0:
            ctx_used = int(live_info["context_used_tokens"])
            last_in = int(live_info.get("last_input_tokens") or ctx_used)
            last_out = int(live_info.get("last_output_tokens") or last_out)
            cache_read = int(live_info.get("cache_read_tokens") or cache_read)
            cache_rate = float(live_info.get("cache_hit_rate") or cache_rate)
            if isinstance(live_info.get("context_limit_tokens"), int) and live_info["context_limit_tokens"] > 0:
                explicit_limit = int(live_info["context_limit_tokens"])
            if isinstance(live_info.get("cumulative_total_tokens"), int):
                cum_tokens = max(cum_tokens, int(live_info["cumulative_total_tokens"]))

        ctx_limit = explicit_limit or self.get_context_window(model_slug, observed_used=ctx_used)
        ctx_pct = round(min(100.0, (ctx_used / ctx_limit) * 100.0), 1) if ctx_limit > 0 and ctx_used > 0 else 0.0
        user_turns = max(turn_count, sum(1 for s in steps if s.get("kind") == "user"))
        mod_files = sorted(
            modified_files_map.values(),
            key=lambda x: (int(x.get("last_step") or 0), str(x.get("path") or "")),
            reverse=True,
        )
        live_act = _derive_codex_live_activity(steps, run_state)
        context = {
            "model": model_slug,
            "context_used_tokens": ctx_used,
            "context_limit_tokens": ctx_limit,
            "context_used_percent": ctx_pct,
            "cache_hit_rate": cache_rate,
            "cache_read_tokens": cache_read,
            "last_input_tokens": last_in,
            "last_output_tokens": last_out,
            "cumulative_total_tokens": cum_tokens,
            "cumulative_new_tokens": max(0, cum_tokens - cache_read),
            "model_calls": sum(1 for s in steps if s.get("kind") == "assistant"),
            "user_turns": user_turns,
        }

        dedup_refs: list[str] = []
        seen_r: set[str] = set()
        for rp in ref_paths:
            if rp not in seen_r:
                seen_r.add(rp)
                dedup_refs.append(rp)

        bundle = {
            "steps": steps,
            "thinking_by_idx": thinking_by_idx,
            "latest_step_index": latest_idx,
            "total_raw_steps": len(steps),
            "run_state": run_state,
            "context": context,
            "modified_files": mod_files,
            "live_activity": live_act,
            "ref_paths": dedup_refs,
            "ctx_rev": hash((tokens_used, ctx_limit, user_turns)) & 0x7FFFFFFF,
            "mod_files_rev": len(mod_files) * 100003 + (mod_files[0]["last_step"] if mod_files else 0),
            "act_rev": hash((run_state, (live_act or {}).get("label"), len(steps), overlay_rev)) & 0x7FFFFFFF,
        }
        with self._lock:
            if len(self._steps_cache) >= self._max_steps_cache:
                oldest_k = next(iter(self._steps_cache.keys()))
                self._steps_cache.pop(oldest_k, None)
            self._steps_cache[conversation_id] = (cache_sig, bundle)
        return bundle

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
        del include_full
        bundle = self._load_thread_steps_full(conversation_id)
        all_steps: list[dict[str, Any]] = bundle["steps"]

        has_more_before = False
        if before_step is not None:
            eligible = [s for s in all_steps if int(s["step_index"]) < before_step]
            has_more_before = len(eligible) > limit
            selected = eligible[-limit:] if len(eligible) > limit else eligible
        elif after_step >= 0:
            selected = [s for s in all_steps if int(s["step_index"]) > after_step][:limit]
        else:
            has_more_before = len(all_steps) > limit
            selected = all_steps[-limit:] if len(all_steps) > limit else list(all_steps)

        out_steps: list[dict[str, Any]] = []
        for s in selected:
            if slim and not include_thinking and s.get("thinking"):
                cp = dict(s)
                cp.pop("thinking", None)
                cp["has_thinking"] = True
                out_steps.append(cp)
            else:
                out_steps.append(s)

        payload: dict[str, Any] = {
            "conversation_id": conversation_id,
            "steps": out_steps,
            "latest_step_index": bundle["latest_step_index"],
            "total_raw_steps": bundle["total_raw_steps"],
            "run_state": bundle["run_state"],
            "context": bundle["context"],
            "live_activity": bundle["live_activity"],
            "has_more_before": has_more_before,
            "ctx_rev": bundle["ctx_rev"],
            "mod_files_rev": bundle["mod_files_rev"],
            "act_rev": bundle["act_rev"],
        }
        if include_modified_files:
            payload["modified_files"] = bundle["modified_files"]
        return payload

    def get_step_thinking(self, conversation_id: str, step_index: int) -> Optional[str]:
        bundle = self._load_thread_steps_full(conversation_id)
        return bundle["thinking_by_idx"].get(step_index)

    def get_referenced_paths(self, conversation_id: str) -> list[str]:
        bundle = self._load_thread_steps_full(conversation_id)
        return list(bundle["ref_paths"])

    def get_active_subagents(self, conversation_id: str) -> list[dict[str, Any]]:
        conn = self._open_ro(self.state_db_path)
        if conn is None:
            return []
        in_progress_ids = self._get_in_progress_thread_ids()
        now_sec = time.time()
        try:
            rows = conn.execute(
                """
                SELECT id, title, name, model, agent_nickname, agent_role, created_at, updated_at,
                       created_at_ms, updated_at_ms
                FROM threads
                WHERE attached_thread_parent_id = ?
                ORDER BY COALESCE(updated_at_ms, updated_at * 1000) DESC
                LIMIT 8
                """,
                (conversation_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                sid = str(r["id"])
                raw_upd = r["updated_at_ms"] or r["updated_at"] or 0
                upd_sec = (float(raw_upd) / 1000.0) if float(raw_upd) > 1e11 else float(raw_upd)
                is_live = sid in in_progress_ids and (now_sec - upd_sec) <= _IN_PROGRESS_STALE_SEC
                if not is_live:
                    continue
                label = str(r["agent_nickname"] or r["agent_role"] or r["name"] or r["title"] or "Codex Subagent")
                out.append(
                    {
                        "id": sid,
                        "title": label[:60],
                        "model": str(r["model"] or ""),
                        "status_label": "执行中",
                        "step_count": 0,
                        "started_at": _epoch_to_iso(r["created_at_ms"] or r["created_at"]),
                        "updated_at": _epoch_to_iso(raw_upd),
                    }
                )
            return out
        except sqlite3.Error:
            return []
        finally:
            conn.close()
