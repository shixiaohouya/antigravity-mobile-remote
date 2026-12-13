"""Async JSON-RPC 2.0 bridge to local `codex app-server --listen stdio://`.

Provides on-demand persistent process lifecycle, thread start/resume/archive/unarchive/rename/compact,
turn start/steer/interrupt, real-time streaming delta overlay for SSE fan-out, and interactive
mobile approval routing for command execution, file changes, and permission requests.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.config import Settings, clean_local_env
from app.indexer.codex_store import CodexStoreReader

_VALID_APPROVAL_POLICIES = {"never", "on-request", "untrusted"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic"}
_STREAM_NOTIFY_MIN_INTERVAL = 0.06  # 60ms coalescing for smooth streaming without SSE flooding


class CodexBridgeError(RuntimeError):
    """Raised when communicating with the local Codex app-server fails."""


@dataclass
class _LiveThreadState:
    thread_id: str
    run_state: str = "RUN_STATE_IDLE"
    active_turn_id: str = ""
    draft_order: list[str] = field(default_factory=list)
    draft_items: dict[str, dict[str, Any]] = field(default_factory=dict)
    rev: int = 0
    last_agent_text: str = ""
    context_used_tokens: int = 0
    context_limit_tokens: int = 0
    cache_read_tokens: int = 0
    cache_hit_rate: float = 0.0
    last_input_tokens: int = 0
    last_output_tokens: int = 0
    cumulative_total_tokens: int = 0
    last_notify_mono: float = 0.0
    pending_notify_handle: Optional[asyncio.TimerHandle] = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "run_state": self.run_state,
            "active_turn_id": self.active_turn_id,
            "draft_items": [dict(self.draft_items[k]) for k in self.draft_order if k in self.draft_items],
            "rev": self.rev,
            "context_used_tokens": self.context_used_tokens,
            "context_limit_tokens": self.context_limit_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_hit_rate": self.cache_hit_rate,
            "last_input_tokens": self.last_input_tokens,
            "last_output_tokens": self.last_output_tokens,
            "cumulative_total_tokens": self.cumulative_total_tokens,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def build_codex_user_inputs(
    prompt_text: str,
    attachments: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Build Codex `UserInput[]` payload using native `localImage` for images and text refs for others."""
    inputs: list[dict[str, Any]] = []
    non_image_lines: list[str] = []
    for att in attachments or []:
        path = str(att.get("stored_path") or att.get("path") or "").strip()
        if not path:
            continue
        mime = str(att.get("mime_type") or "").lower()
        ext = Path(path).suffix.lower()
        if mime.startswith("image/") or ext in _IMAGE_EXTS:
            inputs.append({"type": "localImage", "path": path})
        else:
            fname = str(att.get("filename") or Path(path).name)
            non_image_lines.append(f"- {fname}: {path}")

    body = (prompt_text or "").strip()
    if non_image_lines:
        att_block = "[手机上传附件]\n" + "\n".join(non_image_lines)
        body = f"{body}\n\n{att_block}" if body else att_block
    if body:
        inputs.insert(0, {"type": "text", "text": body})
    return inputs


class CodexBridge:
    """Manages an on-demand `codex app-server --listen stdio://` JSON-RPC connection."""

    def __init__(
        self,
        settings: Settings,
        codex_store: CodexStoreReader,
        *,
        on_transcript_hint: Optional[Callable[[str], None]] = None,
        on_conversation_state: Optional[Callable[[str, str], None]] = None,
        on_turn_completed: Optional[Callable[[str, str, str], Awaitable[None]]] = None,
        on_approval_request: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
        on_question_request: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
    ) -> None:
        self.settings = settings
        self.codex_store = codex_store
        self._on_transcript_hint = on_transcript_hint
        self._on_conversation_state = on_conversation_state
        self._on_turn_completed = on_turn_completed
        self._on_approval_request = on_approval_request
        self._on_question_request = on_question_request

        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task[None]] = None
        self._stderr_task: Optional[asyncio.Task[None]] = None
        self._start_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._req_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._loaded_threads: set[str] = set()
        self._live_threads: dict[str, _LiveThreadState] = {}
        self._thread_approval_policies: dict[str, str] = {}
        self._version_cache: Optional[tuple[float, str]] = None
        self._models_rpc_cache: Optional[tuple[float, list[dict[str, Any]]]] = None
        self._closed = False

        self.codex_store.bind_live_provider(self.get_live_state_snapshot)

    def bind_callbacks(
        self,
        *,
        on_transcript_hint: Optional[Callable[[str], None]] = None,
        on_conversation_state: Optional[Callable[[str, str], None]] = None,
        on_turn_completed: Optional[Callable[[str, str, str], Awaitable[None]]] = None,
        on_approval_request: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
        on_question_request: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
    ) -> None:
        if on_transcript_hint is not None:
            self._on_transcript_hint = on_transcript_hint
        if on_conversation_state is not None:
            self._on_conversation_state = on_conversation_state
        if on_turn_completed is not None:
            self._on_turn_completed = on_turn_completed
        if on_approval_request is not None:
            self._on_approval_request = on_approval_request
        if on_question_request is not None:
            self._on_question_request = on_question_request

    def _resolve_codex_bin(self) -> Optional[str]:
        cand = (self.settings.codex_bin or "").strip()
        if not cand:
            return None
        if os.path.isabs(cand):
            return cand if (os.path.exists(cand) and os.access(cand, os.X_OK)) else None
        return shutil.which(cand)

    def _detect_version_sync(self) -> str:
        now = time.monotonic()
        if self._version_cache is not None and (now - self._version_cache[0]) < 120.0:
            return self._version_cache[1]
        exe = self._resolve_codex_bin()
        if not exe:
            self._version_cache = (now, "")
            return ""
        try:
            out = subprocess.check_output(
                [exe, "--version"],
                stderr=subprocess.STDOUT,
                text=True,
                timeout=2.0,
            ).strip()
        except Exception:
            out = ""
        self._version_cache = (now, out)
        return out

    async def check_status(self) -> dict[str, Any]:
        exe = self._resolve_codex_bin()
        version = await asyncio.to_thread(self._detect_version_sync) if exe else ""
        cfg = await asyncio.to_thread(self.codex_store.read_user_config)
        db_ok = self.codex_store.available
        available = bool(exe) or db_ok
        return {
            "available": available,
            "cli_available": bool(exe),
            "codex_bin": exe or self.settings.codex_bin,
            "version": version,
            "db_available": db_ok,
            "app_server_running": self._is_proc_alive(),
            "default_model": cfg.get("model") or "gpt-6.3-astra",
            "default_effort": cfg.get("model_reasoning_effort") or "medium",
            "default_approval_policy": cfg.get("approval_policy") or "on-request",
            "default_sandbox_mode": cfg.get("sandbox_mode") or "workspace-write",
        }

    def get_live_state_snapshot(self, thread_id: str) -> Optional[dict[str, Any]]:
        st = self._live_threads.get(thread_id)
        if st is None:
            return None
        return st.snapshot()

    def get_thread_approval_policy(self, thread_id: str) -> str:
        return self._thread_approval_policies.get(thread_id, "")

    def set_thread_approval_policy(self, thread_id: str, policy: Optional[str]) -> str:
        clean = (policy or "").strip().lower()
        if clean in ("", "default", "auto"):
            self._thread_approval_policies.pop(thread_id, None)
            return ""
        if clean in _VALID_APPROVAL_POLICIES:
            self._thread_approval_policies[thread_id] = clean
            self.codex_store.set_local_override(thread_id, approval_mode=clean)
            return clean
        return self._thread_approval_policies.get(thread_id, "")

    def _is_proc_alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def _ensure_started(self) -> None:
        if self._is_proc_alive():
            return
        async with self._start_lock:
            if self._is_proc_alive():
                return
            if self._closed:
                raise CodexBridgeError("Codex 桥接服务正在关闭")
            exe = self._resolve_codex_bin()
            if not exe:
                raise CodexBridgeError("未在本机找到 codex CLI，请确认已安装 Codex")

            env = clean_local_env({"CODEX_HOME": str(self.settings.codex_home)})
            try:
                proc = await asyncio.create_subprocess_exec(
                    exe,
                    "app-server",
                    "--listen",
                    "stdio://",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=16 * 1024 * 1024,
                    env=env,
                )
            except OSError as exc:
                raise CodexBridgeError(f"启动 codex app-server 失败: {exc}") from exc

            self._proc = proc
            self._loaded_threads.clear()
            self._reader_task = asyncio.create_task(self._read_stdout_loop(proc), name="codex-rpc-reader")
            self._stderr_task = asyncio.create_task(self._drain_stderr_loop(proc), name="codex-rpc-stderr")

            try:
                await self._send_request_raw(
                    "initialize",
                    {
                        "clientInfo": {
                            "name": "antigravity-mobile-bridge",
                            "title": "Antigravity Mobile Bridge",
                            "version": "2.0.0",
                        }
                    },
                    timeout=15.0,
                )
                await self._send_notification_raw("initialized", {})
            except Exception as exc:
                await self._reset_process(f"initialize failed: {exc}")
                raise CodexBridgeError(f"Codex app-server 握手失败: {exc}") from exc

    async def _reset_process(self, reason: str = "") -> None:
        proc = self._proc
        self._proc = None
        self._loaded_threads.clear()
        pending = list(self._pending.values())
        self._pending.clear()
        for fut in pending:
            if not fut.done():
                fut.set_exception(CodexBridgeError(reason or "Codex app-server 连接已断开"))
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for t in (self._reader_task, self._stderr_task):
            if t is not None and not t.done() and t is not asyncio.current_task():
                t.cancel()
        self._reader_task = None
        self._stderr_task = None

    async def aclose(self) -> None:
        self._closed = True
        for st in self._live_threads.values():
            if st.pending_notify_handle is not None:
                st.pending_notify_handle.cancel()
                st.pending_notify_handle = None
        await self._reset_process("bridge closed")

    async def _write_json_line(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise CodexBridgeError("Codex app-server 未就绪")
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            proc.stdin.write(raw)
            await proc.stdin.drain()

    async def _send_request_raw(
        self,
        method: str,
        params: Optional[dict[str, Any]] = None,
        *,
        timeout: float = 30.0,
    ) -> Any:
        self._req_id += 1
        rid = self._req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[rid] = fut
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        try:
            await self._write_json_line(msg)
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError as exc:
            self._pending.pop(rid, None)
            raise CodexBridgeError(f"Codex RPC 请求超时 ({method})") from exc
        except Exception:
            self._pending.pop(rid, None)
            raise

    async def _send_notification_raw(
        self, method: str, params: Optional[dict[str, Any]] = None
    ) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        await self._write_json_line(msg)

    async def _request(
        self,
        method: str,
        params: Optional[dict[str, Any]] = None,
        *,
        timeout: float = 30.0,
    ) -> Any:
        await self._ensure_started()
        return await self._send_request_raw(method, params, timeout=timeout)

    async def _drain_stderr_loop(self, proc: asyncio.subprocess.Process) -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _read_stdout_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._dispatch_incoming(msg)
        except asyncio.CancelledError:
            return
        except Exception:
            pass
        finally:
            if self._proc is proc:
                await self._reset_process("codex app-server exited")

    def _dispatch_incoming(self, msg: dict[str, Any]) -> None:
        has_id = "id" in msg and msg["id"] is not None
        has_method = isinstance(msg.get("method"), str)

        # 1. Response to our ClientRequest
        if has_id and not has_method:
            rid = msg["id"]
            fut = self._pending.pop(rid, None)
            if fut is not None and not fut.done():
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    err_msg = err.get("message") if isinstance(err, dict) else str(err)
                    fut.set_exception(CodexBridgeError(str(err_msg or "Codex RPC error")))
                else:
                    fut.set_result(msg.get("result"))
            return

        # 2. ServerRequest (e.g. approval prompt from Codex)
        if has_id and has_method:
            asyncio.create_task(
                self._handle_server_request(msg["id"], str(msg["method"]), msg.get("params") or {})
            )
            return

        # 3. ServerNotification (streaming deltas, turn lifecycle, token usage)
        if has_method:
            self._handle_notification(str(msg["method"]), msg.get("params") or {})

    # ---------- ServerRequest (Interactive Approvals) ----------

    async def _handle_server_request(
        self, req_id: Any, method: str, params: dict[str, Any]
    ) -> None:
        thread_id = str(params.get("threadId") or params.get("conversationId") or "").strip()
        if method in (
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
            "item/permissions/requestApproval",
        ):
            if method == "item/commandExecution/requestApproval":
                tool_name = "Codex 命令执行"
                cmd = str(params.get("command") or "").strip()
                cwd = str(params.get("cwd") or "").strip()
                preview = cmd or (f"在 {cwd} 执行命令" if cwd else "执行终端命令")
                reason = str(params.get("reason") or "Codex 请求执行命令，请确认是否放行").strip()
            elif method == "item/fileChange/requestApproval":
                tool_name = "Codex 文件修改"
                grant_root = str(params.get("grantRoot") or "").strip()
                preview = f"修改目录文件: {grant_root}" if grant_root else "应用代码补丁修改文件"
                reason = str(params.get("reason") or "Codex 请求修改工作区文件，请确认是否放行").strip()
            else:
                tool_name = "Codex 权限申请"
                perms = params.get("permissions")
                preview = json.dumps(perms, ensure_ascii=False)[:220] if perms else "申请额外工作区权限"
                reason = str(params.get("reason") or "Codex 请求额外沙箱权限").strip()

            approved = False
            if self._on_approval_request is not None:
                try:
                    decision = await self._on_approval_request(
                        {
                            "engine": "codex",
                            "conversation_id": thread_id,
                            "tool_name": tool_name,
                            "command_preview": preview[:300],
                            "risk_reason": reason[:240],
                            "timeout_seconds": 120.0,
                        }
                    )
                    approved = bool(decision.get("approved"))
                except Exception:
                    approved = False

            if method == "item/permissions/requestApproval":
                result: dict[str, Any] = (
                    {"permissions": params.get("permissions") or {}, "scope": "turn"}
                    if approved
                    else {"permissions": {}}
                )
            else:
                result = {"decision": "accept" if approved else "decline"}

            try:
                await self._write_json_line({"jsonrpc": "2.0", "id": req_id, "result": result})
            except Exception:
                pass
            return

        if method == "item/tool/requestUserInput":
            raw_qs = params.get("questions") or []
            norm_qs: list[dict[str, Any]] = []
            for idx, q in enumerate(raw_qs):
                if not isinstance(q, dict):
                    continue
                qid = str(q.get("id") or f"q{idx + 1}")
                opts: list[dict[str, str]] = []
                for opt in (q.get("options") or []):
                    if isinstance(opt, dict) and opt.get("label"):
                        opts.append(
                            {
                                "label": str(opt["label"]),
                                "description": str(opt.get("description") or ""),
                            }
                        )
                    elif isinstance(opt, str) and opt.strip():
                        opts.append({"label": opt.strip(), "description": ""})
                norm_qs.append(
                    {
                        "id": qid,
                        "header": str(q.get("header") or "").strip(),
                        "question": str(q.get("question") or "").strip(),
                        "options": opts,
                        "is_multi_select": False,
                        "allow_other": bool(q.get("isOther", True)),
                    }
                )

            answers_map: dict[str, dict[str, list[str]]] = {}
            if norm_qs and self._on_question_request is not None:
                try:
                    res = await self._on_question_request(
                        {
                            "engine": "codex",
                            "conversation_id": thread_id,
                            "questions": norm_qs,
                            "timeout_seconds": 180,
                        }
                    )
                    raw_ans = res.get("answers") if isinstance(res, dict) else {}
                    if isinstance(raw_ans, dict):
                        for q in norm_qs:
                            vals = raw_ans.get(q["id"])
                            if isinstance(vals, list):
                                clean_vals = [str(v).strip() for v in vals if str(v).strip()]
                                if clean_vals:
                                    answers_map[q["id"]] = {"answers": clean_vals}
                except Exception:
                    answers_map = {}

            try:
                await self._write_json_line(
                    {"jsonrpc": "2.0", "id": req_id, "result": {"answers": answers_map}}
                )
            except Exception:
                pass
            return

        # Unsupported ServerRequest: return JSON-RPC method-not-found safely so app-server never hangs
        try:
            await self._write_json_line(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unsupported client method: {method}"},
                }
            )
        except Exception:
            pass

    # ---------- ServerNotification (Live Streaming Overlay) ----------

    def _get_or_create_live(self, thread_id: str) -> _LiveThreadState:
        st = self._live_threads.get(thread_id)
        if st is None:
            st = _LiveThreadState(thread_id=thread_id)
            self._live_threads[thread_id] = st
        return st

    def _schedule_stream_hint(self, st: _LiveThreadState, *, immediate: bool = False) -> None:
        st.rev += 1
        cb = self._on_transcript_hint
        if cb is None:
            return
        now = time.monotonic()
        elapsed = now - st.last_notify_mono
        if immediate or elapsed >= _STREAM_NOTIFY_MIN_INTERVAL:
            if st.pending_notify_handle is not None:
                st.pending_notify_handle.cancel()
                st.pending_notify_handle = None
            st.last_notify_mono = now
            try:
                cb(st.thread_id)
            except Exception:
                pass
            return
        if st.pending_notify_handle is None:
            delay = max(0.01, _STREAM_NOTIFY_MIN_INTERVAL - elapsed)
            try:
                loop = asyncio.get_running_loop()
                def _fire() -> None:
                    st.pending_notify_handle = None
                    st.last_notify_mono = time.monotonic()
                    try:
                        cb(st.thread_id)
                    except Exception:
                        pass
                st.pending_notify_handle = loop.call_later(delay, _fire)
            except RuntimeError:
                pass

    def _notify_state(self, thread_id: str, run_state: str) -> None:
        if self._on_conversation_state is not None:
            try:
                self._on_conversation_state(thread_id, run_state)
            except Exception:
                pass

    def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        thread_id = str(params.get("threadId") or "").strip()
        if not thread_id:
            thread_obj = params.get("thread")
            if isinstance(thread_obj, dict):
                thread_id = str(thread_obj.get("id") or "").strip()
        if not thread_id:
            return

        st = self._get_or_create_live(thread_id)

        if method == "turn/started":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            st.active_turn_id = str(turn.get("id") or params.get("turnId") or "")
            st.run_state = "RUN_STATE_RUNNING"
            st.last_agent_text = ""
            self.codex_store.bump_revision()
            self._notify_state(thread_id, "RUN_STATE_RUNNING")
            self._schedule_stream_hint(st, immediate=True)
            return

        if method == "item/started":
            item = params.get("item")
            if isinstance(item, dict):
                item_id = str(item.get("id") or f"draft-{len(st.draft_order)}")
                cp = dict(item)
                cp.setdefault("created_at", _now_iso())
                cp.setdefault("status", "inProgress")
                if item_id not in st.draft_items:
                    st.draft_order.append(item_id)
                st.draft_items[item_id] = cp
                self._schedule_stream_hint(st, immediate=True)
            return

        if method == "item/agentMessage/delta":
            item_id = str(params.get("itemId") or "draft-agent")
            delta = str(params.get("delta") or "")
            if delta:
                entry = st.draft_items.get(item_id)
                if entry is None:
                    entry = {
                        "id": item_id,
                        "type": "agentMessage",
                        "text": "",
                        "status": "inProgress",
                        "created_at": _now_iso(),
                    }
                    st.draft_order.append(item_id)
                    st.draft_items[item_id] = entry
                entry["text"] = str(entry.get("text") or "") + delta
                st.last_agent_text = entry["text"]
                self._schedule_stream_hint(st)
            return

        if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            item_id = str(params.get("itemId") or "draft-reasoning")
            delta = str(params.get("delta") or "")
            if delta:
                entry = st.draft_items.get(item_id)
                if entry is None:
                    entry = {
                        "id": item_id,
                        "type": "reasoning",
                        "summary": "",
                        "status": "inProgress",
                        "created_at": _now_iso(),
                    }
                    st.draft_order.append(item_id)
                    st.draft_items[item_id] = entry
                cur = entry.get("summary")
                if isinstance(cur, list):
                    cur = "\n".join(str(x) for x in cur)
                entry["summary"] = str(cur or "") + delta
                self._schedule_stream_hint(st)
            return

        if method == "item/commandExecution/outputDelta":
            item_id = str(params.get("itemId") or "draft-cmd")
            delta = str(params.get("delta") or "")
            if delta and item_id in st.draft_items:
                entry = st.draft_items[item_id]
                cur = str(entry.get("aggregatedOutput") or "")
                entry["aggregatedOutput"] = (cur + delta)[-4000:]
                self._schedule_stream_hint(st)
            return

        if method == "item/completed":
            item = params.get("item")
            if isinstance(item, dict):
                item_id = str(item.get("id") or "")
                if item.get("type") == "agentMessage" and item.get("text"):
                    st.last_agent_text = str(item["text"])
                if item_id:
                    cp = dict(item)
                    cp.setdefault("status", "completed")
                    cp.setdefault("created_at", _now_iso())
                    if item_id not in st.draft_items:
                        st.draft_order.append(item_id)
                    st.draft_items[item_id] = cp
                self._schedule_stream_hint(st, immediate=True)
            return

        if method == "thread/tokenUsage/updated":
            tu = params.get("tokenUsage") if isinstance(params.get("tokenUsage"), dict) else params
            last_u = tu.get("last") if isinstance(tu.get("last"), dict) else {}
            tot_u = tu.get("total") if isinstance(tu.get("total"), dict) else {}
            last_in = int(last_u.get("inputTokens") or last_u.get("input_tokens") or 0)
            cached = int(last_u.get("cachedInputTokens") or last_u.get("cached_input_tokens") or 0)
            last_out = int(last_u.get("outputTokens") or last_u.get("output_tokens") or 0)
            tot_all = int(tot_u.get("totalTokens") or tot_u.get("total_tokens") or 0)
            win = int(tu.get("modelContextWindow") or tu.get("model_context_window") or 0)
            if last_in > 0:
                st.context_used_tokens = last_in
                st.last_input_tokens = last_in
                st.cache_read_tokens = cached
                st.cache_hit_rate = round((cached / last_in) * 100.0, 1)
            if last_out > 0:
                st.last_output_tokens = last_out
            if tot_all > 0:
                st.cumulative_total_tokens = max(st.cumulative_total_tokens, tot_all)
            if win > 0:
                st.context_limit_tokens = win
            self._schedule_stream_hint(st)
            return

        if method == "turn/completed":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            status = str(turn.get("status") or params.get("status") or "completed")
            st.active_turn_id = ""
            st.run_state = "RUN_STATE_IDLE"
            snippet = st.last_agent_text.strip()[:160]
            # Keep drafts briefly until SQLite WAL flush settles, then clear on next refresh
            st.draft_items.clear()
            st.draft_order.clear()
            self.codex_store.clear_thread_cache(thread_id)
            self._notify_state(thread_id, "RUN_STATE_IDLE")
            self._schedule_stream_hint(st, immediate=True)
            if self._on_turn_completed is not None:
                asyncio.create_task(self._on_turn_completed(thread_id, status, snippet))
            return

        if method == "thread/status/changed":
            status_obj = params.get("status")
            stype = (
                str(status_obj.get("type") or "")
                if isinstance(status_obj, dict)
                else str(status_obj or "")
            ).lower()
            if stype == "active":
                st.run_state = "RUN_STATE_RUNNING"
                self._notify_state(thread_id, "RUN_STATE_RUNNING")
            elif stype in ("idle", "notloaded"):
                st.run_state = "RUN_STATE_IDLE"
                self._notify_state(thread_id, "RUN_STATE_IDLE")
            self._schedule_stream_hint(st, immediate=True)

    # ---------- High-level Actions ----------

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Return available Codex models (fast cache read; optional RPC refresh)."""
        cached_disk = await asyncio.to_thread(self.codex_store.list_models_from_cache)
        if not force_refresh and cached_disk:
            return cached_disk

        now = time.monotonic()
        if not force_refresh and self._models_rpc_cache is not None and (now - self._models_rpc_cache[0]) < 60.0:
            return [dict(m) for m in self._models_rpc_cache[1]]

        try:
            res = await self._request("model/list", {"includeHidden": False}, timeout=12.0)
            data = res.get("data") if isinstance(res, dict) else []
            out: list[dict[str, Any]] = []
            if isinstance(data, list):
                for m in data:
                    if not isinstance(m, dict):
                        continue
                    slug = str(m.get("model") or m.get("id") or "").strip()
                    if not slug:
                        continue
                    effs = [
                        str(x.get("reasoningEffort") or x.get("effort") or "").strip()
                        for x in (m.get("supportedReasoningEfforts") or [])
                        if isinstance(x, dict)
                    ]
                    effs = [e for e in effs if e]
                    out.append(
                        {
                            "id": slug,
                            "label": str(m.get("displayName") or slug).strip(),
                            "engine": "codex",
                            "default_effort": str(m.get("defaultReasoningEffort") or "medium").strip(),
                            "supported_efforts": effs or ["low", "medium", "high"],
                            "context_window": int(m.get("contextWindow") or 272_000),
                            "description": str(m.get("description") or "").strip()[:160],
                        }
                    )
            if out:
                # Merge cached models (preserving config default / models_cache order like gpt-6.3-astra)
                merged: list[dict[str, Any]] = []
                seen: set[str] = set()
                for m in cached_disk + out:
                    mid = str(m.get("id") or "")
                    if mid and mid not in seen:
                        seen.add(mid)
                        merged.append(m)
                self._models_rpc_cache = (now, merged)
                return [dict(m) for m in merged]
        except Exception:
            pass
        return cached_disk

    async def create_conversation(
        self,
        *,
        prompt_text: str = "",
        cwd: Optional[str] = None,
        title: Optional[str] = None,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        approval_policy: Optional[str] = None,
        attachments: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if cwd and cwd.strip():
            params["cwd"] = cwd.strip()
        if model and model.strip():
            params["model"] = model.strip()
        clean_ap = (approval_policy or "").strip().lower()
        if clean_ap in _VALID_APPROVAL_POLICIES:
            params["approvalPolicy"] = clean_ap

        res = await self._request("thread/start", params, timeout=25.0)
        thread_obj = res.get("thread") if isinstance(res, dict) else None
        if not isinstance(thread_obj, dict) or not thread_obj.get("id"):
            raise CodexBridgeError("Codex 未返回有效会话 ID")
        thread_id = str(thread_obj["id"])
        self._loaded_threads.add(thread_id)
        if clean_ap in _VALID_APPROVAL_POLICIES:
            self._thread_approval_policies[thread_id] = clean_ap

        if title and title.strip():
            try:
                await self._request("thread/name/set", {"threadId": thread_id, "name": title.strip()})
                self.codex_store.set_local_override(thread_id, title=title.strip())
            except Exception:
                pass

        if model and model.strip():
            self.codex_store.set_local_override(thread_id, model=model.strip())
        if reasoning_effort and reasoning_effort.strip():
            self.codex_store.set_local_override(thread_id, reasoning_effort=reasoning_effort.strip())

        inputs = build_codex_user_inputs(prompt_text, attachments)
        if inputs:
            st = self._get_or_create_live(thread_id)
            st.run_state = "RUN_STATE_RUNNING"
            turn_params: dict[str, Any] = {"threadId": thread_id, "input": inputs}
            if model and model.strip():
                turn_params["model"] = model.strip()
            if reasoning_effort and reasoning_effort.strip():
                turn_params["effort"] = reasoning_effort.strip()
            if clean_ap in _VALID_APPROVAL_POLICIES:
                turn_params["approvalPolicy"] = clean_ap
            t_res = await self._request("turn/start", turn_params, timeout=25.0)
            turn_obj = t_res.get("turn") if isinstance(t_res, dict) else {}
            if isinstance(turn_obj, dict) and turn_obj.get("id"):
                st.active_turn_id = str(turn_obj["id"])
            self._notify_state(thread_id, "RUN_STATE_RUNNING")
            self._schedule_stream_hint(st, immediate=True)

        self.codex_store.clear_thread_cache(thread_id)
        saved = await asyncio.to_thread(self.codex_store.get_conversation, thread_id)
        if saved:
            if inputs and saved.get("run_state") != "RUN_STATE_RUNNING":
                saved["run_state"] = "RUN_STATE_RUNNING"
            return saved

        now_iso = _now_iso()
        return {
            "id": thread_id,
            "engine": "codex",
            "project_id": "",
            "project_name": Path(cwd).name if cwd else "Codex",
            "title": (title or prompt_text or "(未命名会话)").strip().splitlines()[0][:60],
            "summary": "",
            "run_state": "RUN_STATE_RUNNING" if inputs else "RUN_STATE_IDLE",
            "model": str(model or thread_obj.get("model") or ""),
            "reasoning_effort": str(reasoning_effort or ""),
            "approval_mode": clean_ap,
            "cwd": cwd or "",
            "created_at": now_iso,
            "updated_at": now_iso,
            "step_count": 0,
            "pinned": False,
            "starred": False,
            "archived": False,
        }

    async def _ensure_thread_loaded(
        self,
        thread_id: str,
        *,
        model: Optional[str] = None,
        approval_policy: Optional[str] = None,
    ) -> None:
        if thread_id in self._loaded_threads and not approval_policy:
            return
        params: dict[str, Any] = {"threadId": thread_id}
        if model and model.strip():
            params["model"] = model.strip()
        clean_ap = (approval_policy or "").strip().lower()
        if clean_ap in _VALID_APPROVAL_POLICIES:
            params["approvalPolicy"] = clean_ap
        await self._request("thread/resume", params, timeout=25.0)
        self._loaded_threads.add(thread_id)

    async def send_message(
        self,
        thread_id: str,
        *,
        prompt_text: str,
        attachments: Optional[list[dict[str, Any]]] = None,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        approval_policy: Optional[str] = None,
    ) -> dict[str, Any]:
        inputs = build_codex_user_inputs(prompt_text, attachments)
        if not inputs:
            raise CodexBridgeError("消息内容与附件不能同时为空")

        if approval_policy is not None:
            self.set_thread_approval_policy(thread_id, approval_policy)
        effective_ap = self._thread_approval_policies.get(thread_id, "")

        if model and model.strip():
            self.codex_store.set_local_override(thread_id, model=model.strip())
        if reasoning_effort and reasoning_effort.strip():
            self.codex_store.set_local_override(thread_id, reasoning_effort=reasoning_effort.strip())

        st = self._get_or_create_live(thread_id)

        # If a turn is actively running under our bridge, use native turn/steer!
        if st.run_state == "RUN_STATE_RUNNING" and st.active_turn_id and thread_id in self._loaded_threads:
            try:
                res = await self._request(
                    "turn/steer",
                    {
                        "threadId": thread_id,
                        "expectedTurnId": st.active_turn_id,
                        "input": inputs,
                    },
                    timeout=15.0,
                )
                self._schedule_stream_hint(st, immediate=True)
                return {"ok": True, "mode": "steer", "result": res}
            except CodexBridgeError:
                pass

        await self._ensure_thread_loaded(
            thread_id,
            model=model,
            approval_policy=effective_ap or None,
        )

        st.run_state = "RUN_STATE_RUNNING"
        turn_params: dict[str, Any] = {"threadId": thread_id, "input": inputs}
        if model and model.strip():
            turn_params["model"] = model.strip()
        if reasoning_effort and reasoning_effort.strip():
            turn_params["effort"] = reasoning_effort.strip()
        if effective_ap in _VALID_APPROVAL_POLICIES:
            turn_params["approvalPolicy"] = effective_ap

        res = await self._request("turn/start", turn_params, timeout=25.0)
        turn_obj = res.get("turn") if isinstance(res, dict) else {}
        if isinstance(turn_obj, dict) and turn_obj.get("id"):
            st.active_turn_id = str(turn_obj["id"])
        self._notify_state(thread_id, "RUN_STATE_RUNNING")
        self._schedule_stream_hint(st, immediate=True)
        return {"ok": True, "mode": "turn_start", "result": res}

    async def send_stop_signal(self, thread_id: str) -> dict[str, Any]:
        st = self._live_threads.get(thread_id)
        if st is None or not st.active_turn_id:
            if st is not None:
                st.run_state = "RUN_STATE_IDLE"
                self._notify_state(thread_id, "RUN_STATE_IDLE")
            return {"ok": True, "interrupted": False, "note": "no active bridge turn"}
        st.run_state = "RUN_STATE_CANCELLING"
        self._notify_state(thread_id, "RUN_STATE_CANCELLING")
        try:
            await self._request(
                "turn/interrupt",
                {"threadId": thread_id, "turnId": st.active_turn_id},
                timeout=10.0,
            )
            return {"ok": True, "interrupted": True}
        except CodexBridgeError as exc:
            return {"ok": False, "interrupted": False, "error": str(exc)}

    async def compact_conversation(self, thread_id: str) -> dict[str, Any]:
        await self._ensure_thread_loaded(thread_id)
        res = await self._request("thread/compact/start", {"threadId": thread_id}, timeout=20.0)
        self.codex_store.clear_thread_cache(thread_id)
        return {"ok": True, "result": res}

    async def update_conversation(
        self, thread_id: str, annotations: dict[str, Any]
    ) -> dict[str, Any]:
        if "archived" in annotations and annotations["archived"] is not None:
            want_arch = bool(annotations["archived"])
            method = "thread/archive" if want_arch else "thread/unarchive"
            await self._request(method, {"threadId": thread_id}, timeout=15.0)
            self.codex_store.set_local_override(thread_id, archived=want_arch)

        if "title" in annotations and annotations["title"] is not None:
            new_name = str(annotations["title"]).strip()
            if new_name:
                await self._request(
                    "thread/name/set", {"threadId": thread_id, "name": new_name}, timeout=15.0
                )
                self.codex_store.set_local_override(thread_id, title=new_name)

        if "pinned" in annotations and annotations["pinned"] is not None:
            self.codex_store.set_local_override(thread_id, pinned=bool(annotations["pinned"]))

        if "starred" in annotations and annotations["starred"] is not None:
            self.codex_store.set_local_override(thread_id, starred=bool(annotations["starred"]))

        if "approval_mode" in annotations and annotations["approval_mode"] is not None:
            self.set_thread_approval_policy(thread_id, str(annotations["approval_mode"]))

        if "reasoning_effort" in annotations and annotations["reasoning_effort"] is not None:
            self.codex_store.set_local_override(
                thread_id, reasoning_effort=str(annotations["reasoning_effort"]).strip()
            )

        self.codex_store.clear_thread_cache(thread_id)
        return await asyncio.to_thread(self.codex_store.get_conversation, thread_id) or {
            "id": thread_id,
            "engine": "codex",
        }
