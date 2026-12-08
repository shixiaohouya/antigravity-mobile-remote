"""Official Antigravity Desktop bridge via ConversationService HTTP+JSON and agentapi."""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import Settings, clean_local_env


class DesktopBridgeError(RuntimeError):
    """Raised when an Antigravity Desktop bridge operation fails."""


class DesktopBridge:
    """Controls the live Antigravity Desktop App via documented official interfaces.

    - Reads/creates/updates conversations via Connect HTTP+JSON ConversationService
      with `trust_env=False` (completely immune to macOS proxy / TUN hijacking).
    - Sends follow-up messages to existing desktop conversations via official `agentapi`.
    - Lists available models via official `agy models` (cached).
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._models_cache: list[dict[str, str]] = []
        self._models_cache_ts: float = 0.0
        self._ls_status_cache: Optional[dict[str, Any]] = None
        self._ls_status_cache_ts: float = 0.0
        self._ls_status_cache_addr: str = ""
        self._last_list_was_complete: bool = False
        self._last_list_complete_var: contextvars.ContextVar[Optional[bool]] = (
            contextvars.ContextVar(f"agy_list_complete_{id(self)}", default=None)
        )
        # Persistent loopback HTTP/1.1 keep-alive pool bound to the owning event loop
        self._http_client: Optional[httpx.AsyncClient] = None
        self._http_loop: Optional[asyncio.AbstractEventLoop] = None
        self._agentapi_available_cache: Optional[bool] = None

    @property
    def last_list_was_complete(self) -> bool:
        scoped = self._last_list_complete_var.get()
        if scoped is not None:
            return scoped
        return self._last_list_was_complete

    @last_list_was_complete.setter
    def last_list_was_complete(self, value: bool) -> None:
        bval = bool(value)
        self._last_list_was_complete = bval
        self._last_list_complete_var.set(bval)

    def begin_list_completeness_scope(self) -> contextvars.Token[Optional[bool]]:
        """Isolate `last_list_was_complete` per asyncio task so quick_sync cannot race deep_sync."""
        return self._last_list_complete_var.set(False)

    def end_list_completeness_scope(self, token: contextvars.Token[Optional[bool]]) -> None:
        self._last_list_complete_var.reset(token)

    def _is_agentapi_available(self) -> bool:
        if self._agentapi_available_cache is None:
            self._agentapi_available_cache = Path(self.settings.agentapi_bin).exists() or bool(
                os.access(self.settings.agentapi_bin, os.X_OK)
            )
        return self._agentapi_available_cache

    def _get_http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._http_client is not None and not self._http_client.is_closed and self._http_loop is loop:
            return self._http_client
        # trust_env=False guarantees local loopback requests bypass HTTP_PROXY / TUN
        self._http_client = httpx.AsyncClient(
            trust_env=False,
            limits=httpx.Limits(
                max_keepalive_connections=8,
                max_connections=16,
                keepalive_expiry=60.0,
            ),
        )
        self._http_loop = loop
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            try:
                await self._http_client.aclose()
            except Exception:
                pass
        self._http_client = None
        self._http_loop = None

    def _ls_headers_and_base(self) -> tuple[str, dict[str, str]]:
        addr, csrf = self.settings.get_ls_credentials()
        if not addr or not csrf:
            raise DesktopBridgeError(
                "未检测到运行中的 Antigravity 桌面端连接凭证（ANTIGRAVITY_LS_ADDRESS / CSRF）。"
                "请通过 Antigravity Sidecar 或注入环境变量启动网关。"
            )
        base_url = f"http://{addr}"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        }
        return base_url, headers

    async def _call_conversation_service(
        self, method: str, payload: dict[str, Any], timeout: float = 15.0
    ) -> dict[str, Any]:
        base_url, headers = self._ls_headers_and_base()
        addr = base_url.removeprefix("http://")
        url = f"{base_url}/product.v1.ConversationService/{method}"
        client = self._get_http_client()
        try:
            resp = await client.post(url, headers=headers, json=payload, timeout=timeout)
        except httpx.HTTPError as exc:
            raise DesktopBridgeError(f"无法连接 Antigravity 桌面端 ({url}): {exc}") from exc

        if resp.status_code != 200:
            raise DesktopBridgeError(
                f"ConversationService/{method} 返回 HTTP {resp.status_code}: {resp.text[:300]}"
            )
        try:
            parsed = resp.json()
        except Exception as exc:
            raise DesktopBridgeError(f"ConversationService/{method} JSON 解析失败: {exc}") from exc

        # Any successful LS RPC proves LS is reachable right now — refresh status cache for free
        if addr:
            self._ls_status_cache = {
                "ls_configured": True,
                "ls_address": addr,
                "ls_reachable": True,
                "agentapi_bin": self.settings.agentapi_bin,
                "agentapi_available": self._is_agentapi_available(),
                "error": "",
            }
            self._ls_status_cache_addr = addr
            self._ls_status_cache_ts = time.monotonic()
        return parsed

    async def check_ls_status(self, *, force: bool = False, ttl_seconds: float = 10.0) -> dict[str, Any]:
        addr, csrf = self.settings.get_ls_credentials()
        now = time.monotonic()
        if (
            not force
            and addr
            and csrf
            and self._ls_status_cache is not None
            and self._ls_status_cache_addr == addr
            and (now - self._ls_status_cache_ts) < ttl_seconds
        ):
            return dict(self._ls_status_cache)

        agentapi_exists = self._is_agentapi_available()
        status: dict[str, Any] = {
            "ls_configured": bool(addr and csrf),
            "ls_address": addr or "",
            "ls_reachable": False,
            "agentapi_bin": self.settings.agentapi_bin,
            "agentapi_available": agentapi_exists,
            "error": "",
        }
        if not addr or not csrf:
            self._ls_status_cache = None
            return status
        try:
            await self._call_conversation_service("ListConversations", {"pageSize": 1}, timeout=4.0)
            status["ls_reachable"] = True
        except Exception as exc:
            status["error"] = str(exc)
        self._ls_status_cache = dict(status)
        self._ls_status_cache_addr = addr
        self._ls_status_cache_ts = time.monotonic()
        return status

    async def list_conversations_live(
        self,
        *,
        page_size: int = 50,
        max_pages: int = 5,
        include_archived: bool = False,
        timeout: float = 15.0,
    ) -> list[dict[str, Any]]:
        all_items: list[dict[str, Any]] = []
        page_token = ""
        self.last_list_was_complete = False
        # Clamp pageSize <= 50 to avoid LS super-linear latency cliff measured at pageSize=100
        # (135ms @ 50 vs 4,084-6,667ms @ 100), and filter top-level conversations server-side.
        safe_page_size = min(max(page_size, 1), 50)
        for _ in range(max_pages):
            body: dict[str, Any] = {
                "pageSize": safe_page_size,
                "includeArchived": include_archived,
                "parentConversationId": "",
            }
            if page_token:
                body["pageToken"] = page_token
            data = await self._call_conversation_service(
                "ListConversations", body, timeout=timeout
            )
            items = data.get("conversations") or []
            if isinstance(items, list):
                all_items.extend(items)
            page_token = str(data.get("nextPageToken") or "")
            if not page_token or not items:
                self.last_list_was_complete = True
                break
        return all_items

    async def get_conversation_live(
        self, conversation_id: str, *, timeout: float = 15.0
    ) -> dict[str, Any]:
        return await self._call_conversation_service(
            "GetConversation", {"conversationId": conversation_id}, timeout=timeout
        )

    async def create_conversation(
        self,
        *,
        prompt_text: str,
        project_id: Optional[str] = None,
        title: Optional[str] = None,
        model: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Create a new desktop conversation and immediately submit initial prompt."""
        body: dict[str, Any] = {}
        if project_id:
            body["projectId"] = project_id
        if title:
            body["title"] = title
        if model:
            body["model"] = model
        if tags:
            body["tags"] = tags
        if prompt_text.strip():
            body["prompt"] = [{"text": prompt_text}]

        res = await self._call_conversation_service("CreateConversation", body, timeout=20.0)
        return res.get("conversation") or res

    async def update_conversation(
        self, conversation_id: str, annotations: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._call_conversation_service(
            "UpdateConversation",
            {"conversationId": conversation_id, "annotations": annotations},
        )

    async def send_message(
        self,
        conversation_id: str,
        prompt_text: str,
        *,
        title: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        """Send a message to an existing desktop conversation via official `agentapi send-message`.

        When `model` is specified, uses the Sidecar-native `--as-user --model=<id>` mode to
        switch models seamlessly inside the existing conversation (automatically falling back
        to legacy agent message mode if `--as-user` is unavailable outside a Sidecar host).
        """
        if not prompt_text.strip():
            raise DesktopBridgeError("发送内容不能为空")

        addr, csrf = self.settings.get_ls_credentials()
        extra_env: dict[str, str] = {}
        if addr:
            extra_env["ANTIGRAVITY_LS_ADDRESS"] = addr
        if csrf:
            extra_env["ANTIGRAVITY_CSRF_TOKEN"] = csrf

        clean_model = (model or "").strip()
        raw_body = prompt_text.strip()

        async def _exec(cmd: list[str]) -> tuple[int, str, str]:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=clean_local_env(extra_env),
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=20.0)
            except asyncio.TimeoutError:
                proc.kill()
                raise DesktopBridgeError("调用 agentapi send-message 超时（20s）")
            return (
                int(proc.returncode or 0),
                stdout_b.decode("utf-8", errors="replace").strip(),
                stderr_b.decode("utf-8", errors="replace").strip(),
            )

        # Sidecar native `--as-user --model=<id>`: real user turn with live in-chat model switching
        if clean_model:
            user_cmd = [
                self.settings.agentapi_bin,
                "send-message",
                "--as-user",
                f"--model={clean_model}",
                conversation_id,
                raw_body,
            ]
            rc, stdout_s, stderr_s = await _exec(user_cmd)
            if rc == 0:
                return {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "model": clean_model,
                    "as_user": True,
                    "stdout": stdout_s,
                    "stderr": stderr_s,
                }
            # Only fall back if environment lacks sidecar `--as-user` privilege
            err_lower = f"{stderr_s} {stdout_s}".lower()
            if "sidecar" not in err_lower and "as-user" not in err_lower and "unknown flag" not in err_lower:
                raise DesktopBridgeError(
                    f"切换模型发送失败 (code={rc}): {stderr_s or stdout_s}"
                )

        cmd = [self.settings.agentapi_bin, "send-message"]
        cmd.append(f"--title={title or 'MobileBridge'}")
        now_hhmm = datetime.now().strftime("%H:%M")
        quote_hint = (
            "\n\n[桌面端回显规范：1) 若本轮需调用多步工具，先用 update_focus 标注 `📱 手机：<简短动作>` 方便电脑端实时看见进度；"
            f"2) 最终回复最顶部必须使用 Google Material 轻雾蓝胶囊徽章（C3）完整回显用户刚发来的手机原话（手机端会自动隐藏此块，绝不重复），固定格式为：\n"
            f"$\\colorbox{{#E8F0FE}}{{\\color{{#1967D2}}\\;\\text{{📱 手机指令 · {now_hhmm}}}\\;}}$\n\n"
            "> **<用户手机发来的完整原话（若多行则每行前加 `>`，各自加粗或正文直出均可）>**\n"
            "> 附件：[文件名](file:///本地绝对路径)（仅当本次带有附件时附上此行）\n"
            "然后空一行正常作答]"
        )
        body = raw_body
        if not body.startswith("[来自手机端]"):
            body = f"[来自手机端]\n{body}"
        if "[桌面端回显规范：" not in body and not body.endswith("/compact"):
            body = f"{body}{quote_hint}"
        cmd.extend([conversation_id, body])

        rc, stdout_s, stderr_s = await _exec(cmd)
        if rc != 0:
            raise DesktopBridgeError(
                f"agentapi send-message 失败 (code={rc}): {stderr_s or stdout_s}"
            )
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "model": clean_model or None,
            "as_user": False,
            "stdout": stdout_s,
            "stderr": stderr_s,
        }

    async def send_stop_signal(self, conversation_id: str) -> dict[str, Any]:
        """Inject a high-priority internal stop directive via `agentapi send-message` (hidden from user bubbles)."""
        cid = (conversation_id or "").strip()
        if not cid:
            raise DesktopBridgeError("会话 ID 不能为空")

        addr, csrf = self.settings.get_ls_credentials()
        extra_env: dict[str, str] = {}
        if addr:
            extra_env["ANTIGRAVITY_LS_ADDRESS"] = addr
        if csrf:
            extra_env["ANTIGRAVITY_CSRF_TOKEN"] = csrf

        stop_body = (
            "[手机端停止信号] 用户已从手机端点击“停止”，请立即中止当前任务的一切后续工具调用、"
            "文件修改、命令执行与子代理调度，不要继续生成长文，用一句话确认已停止并等待用户下一步指令即可。"
        )
        cmd = [
            self.settings.agentapi_bin,
            "send-message",
            "--title=MobileStop",
            cid,
            stop_body,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=clean_local_env(extra_env),
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=12.0)
        except asyncio.TimeoutError:
            proc.kill()
            raise DesktopBridgeError("发送停止指令超时（12s）")
        rc = int(proc.returncode or 0)
        stdout_s = stdout_b.decode("utf-8", errors="replace").strip()
        stderr_s = stderr_b.decode("utf-8", errors="replace").strip()
        if rc != 0:
            raise DesktopBridgeError(f"发送停止指令失败 (code={rc}): {stderr_s or stdout_s}")
        return {"ok": True, "conversation_id": cid, "stdout": stdout_s}

    async def list_models(self, force_refresh: bool = False) -> list[dict[str, str]]:
        """List available Antigravity models via `agy models` (cached for 30 minutes)."""
        now = time.time()
        if not force_refresh and self._models_cache and (now - self._models_cache_ts) < 1800:
            return list(self._models_cache)

        try:
            proc = await asyncio.create_subprocess_exec(
                self.settings.agy_bin,
                "models",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=clean_local_env(),
            )
        except OSError:
            return list(self._models_cache)

        try:
            stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
        except asyncio.TimeoutError:
            proc.kill()
            return list(self._models_cache)

        raw = stdout_b.decode("utf-8", errors="replace")
        ansi_re = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
        # When stdout is a TTY, `agy models` pads with >=2 spaces; when piped, it uses a single `\t`.
        models: list[dict[str, str]] = []
        line_re = re.compile(r"^([a-z0-9][a-z0-9\-_.]+)(?:\t+|\s{2,})(.+)$")
        for line in raw.splitlines():
            clean_line = ansi_re.sub("", line.split("\r")[-1]).strip()
            m = line_re.match(clean_line)
            if m:
                models.append({"id": m.group(1).strip(), "label": m.group(2).strip()})

        if models:
            self._models_cache = models
            self._models_cache_ts = now
        return list(self._models_cache)

    async def get_git_diff_summary(self, folder_path: str) -> dict[str, Any]:
        """Collect lightweight git status + unified diff summary when folder is a Git repo."""
        folder = Path(folder_path)
        if not folder_path or not folder.exists() or not (folder / ".git").exists():
            return {"is_git": False, "status": [], "diff": ""}

        async def _run_git(*args: str) -> str:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                str(folder),
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=clean_local_env(),
            )
            try:
                out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
                return out_b.decode("utf-8", errors="replace") if proc.returncode == 0 else ""
            except asyncio.TimeoutError:
                proc.kill()
                return ""

        status_raw = await _run_git("status", "--porcelain")
        diff_raw = await _run_git("diff", "--stat", "--patch", "-U2")
        status_items = []
        for line in status_raw.splitlines():
            if len(line) >= 4:
                status_items.append({"code": line[:2].strip(), "file": line[3:].strip()})

        # Cap diff payload to keep 5G responses fast
        max_diff = 32_000
        truncated = len(diff_raw) > max_diff
        return {
            "is_git": True,
            "folder": str(folder),
            "status": status_items,
            "diff": diff_raw[:max_diff],
            "diff_truncated": truncated,
        }
