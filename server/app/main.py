"""FastAPI backend for Antigravity Mobile Bridge (Stage 1 Core Engine)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import mimetypes
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import segno
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from app.adapters.desktop_bridge import DesktopBridge, DesktopBridgeError
from app.attachments import build_prompt_with_attachments, save_uploaded_file
from app.auth import AuthManager, extract_token, is_localhost_request
from app.config import PROJECT_ROOT, Settings, detect_lan_ipv4, load_settings
from app.docs_reader import read_safe_document
from app.events import EventHub
from app.indexer.store import ConversationIndexStore
from app.push import WebPushManager
from app.skills import SkillRegistry
from app.webauthn_lock import FaceIdLockManager, resolve_webauthn_rp


# ---------- Pydantic Request Schemas ----------

class PairRequest(BaseModel):
    pin: Optional[str] = None
    qr_secret: Optional[str] = None
    device_name: str = Field(default="iPhone", max_length=64)


class CreateConversationRequest(BaseModel):
    project_id: Optional[str] = None
    title: Optional[str] = None
    model: Optional[str] = None
    prompt: str = ""
    attachment_ids: list[str] = Field(default_factory=list)


class SendMessageRequest(BaseModel):
    content: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    title: Optional[str] = None


class UpdateConversationRequest(BaseModel):
    title: Optional[str] = None
    pinned: Optional[bool] = None
    starred: Optional[bool] = None
    archived: Optional[bool] = None


class RuntimeHeartbeatRequest(BaseModel):
    ls_address: str
    csrf_token: str


class HookStopRequest(BaseModel):
    conversation_id: str = ""
    termination_reason: str = "NO_TOOL_CALL"
    fully_idle: bool = True
    error: str = ""
    last_user_input: str = ""
    ls_address: str = ""
    csrf_token: str = ""


class HookPreToolRequest(BaseModel):
    conversation_id: str = ""
    tool_name: str = ""
    command_preview: str = ""
    risk_reason: str = ""
    workspace_name: str = ""
    timeout_seconds: int = Field(default=55, ge=5, le=120)
    require_mobile_online: bool = True


class HookActivityRequest(BaseModel):
    conversation_id: str = ""
    event: str = "pre_invocation"
    invocation_num: int = 0
    ls_address: str = ""
    csrf_token: str = ""


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(allow|deny)$")
    reason: Optional[str] = None


class PushKeysSchema(BaseModel):
    p256dh: str
    auth: str


class PushSubscribeRequest(BaseModel):
    endpoint: str
    keys: PushKeysSchema


class PushUnsubscribeRequest(BaseModel):
    endpoint: Optional[str] = None


class WebAuthnCredentialRequest(BaseModel):
    credential: dict[str, Any]


class PinUnlockRequest(BaseModel):
    pin: str = Field(min_length=6, max_length=6)


class NonSSEGZipMiddleware:
    """Apply GZip compression to JSON/static responses while strictly bypassing SSE `/stream` routes."""

    def __init__(self, app: Any, minimum_size: int = 500, compresslevel: int = 5) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = str(scope.get("path") or "")
            if not path.endswith("/stream"):
                await self.gzip(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ---------- App Factory ----------

def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or load_settings()
    auth = AuthManager(cfg.auth_path)
    store = ConversationIndexStore(cfg)
    bridge = DesktopBridge(cfg)
    events = EventHub(cfg.data_dir / "notifications.json")
    skills_registry = SkillRegistry(cfg)
    push_mgr = WebPushManager(cfg.data_dir / "webpush.json")
    faceid_mgr = FaceIdLockManager(cfg.data_dir / "webauthn.json")

    deep_sync_lock = asyncio.Lock()
    quick_sync_task: Optional[asyncio.Task[dict[str, Any]]] = None
    last_quick_sync_ts: float = 0.0
    last_quick_sync_result: dict[str, Any] = {}

    async def _run_quick_sync_once(*, page_size: int = 20) -> dict[str, Any]:
        nonlocal last_quick_sync_ts, last_quick_sync_result
        projects_map = await asyncio.to_thread(store.sync_projects)
        live_merged = 0
        ls_error = ""
        try:
            live_items = await bridge.list_conversations_live(
                page_size=page_size,
                max_pages=1,
                include_archived=True,
                timeout=4.5,
            )
            live_merged = await asyncio.to_thread(
                store.merge_live_conversations, live_items, projects_map
            )
        except Exception as exc:
            ls_error = str(exc)
        t_stats = await asyncio.to_thread(store.sync_transcripts)
        res = {
            "mode": "quick",
            "projects": len(projects_map),
            "live_merged": live_merged,
            "transcripts_scanned": t_stats["scanned"],
            "transcripts_parsed": t_stats["parsed"],
            "ls_error": ls_error,
        }
        last_quick_sync_ts = time.monotonic()
        last_quick_sync_result = res
        return res

    async def quick_sync(*, force: bool = True, page_size: int = 20) -> dict[str, Any]:
        """Fast single-flight foreground sync (~0.7s): never blocked by deep background sync."""
        nonlocal quick_sync_task
        now = time.monotonic()
        # Coalesce bursts (e.g., concurrent conversations + projects/grouped refresh=true)
        if quick_sync_task is not None and not quick_sync_task.done():
            return await asyncio.shield(quick_sync_task)
        if last_quick_sync_result and (now - last_quick_sync_ts) < (1.5 if force else 10.0):
            return dict(last_quick_sync_result)

        task = asyncio.create_task(_run_quick_sync_once(page_size=page_size))
        quick_sync_task = task
        try:
            return await asyncio.shield(task)
        finally:
            if quick_sync_task is task and task.done():
                quick_sync_task = None

    async def deep_sync(*, max_pages: int = 3) -> dict[str, Any]:
        """Low-frequency deep historical sync (startup + every 5 min); isolated from quick_sync."""
        async with deep_sync_lock:
            projects_map = await asyncio.to_thread(store.sync_projects)
            live_merged = 0
            ls_error = ""
            try:
                live_items = await bridge.list_conversations_live(
                    page_size=100,
                    max_pages=max_pages,
                    include_archived=True,
                    timeout=18.0,
                )
                live_merged = await asyncio.to_thread(
                    store.merge_live_conversations, live_items, projects_map
                )
            except Exception as exc:
                ls_error = str(exc)
            t_stats = await asyncio.to_thread(store.sync_transcripts)
            return {
                "mode": "deep",
                "projects": len(projects_map),
                "live_merged": live_merged,
                "transcripts_scanned": t_stats["scanned"],
                "transcripts_parsed": t_stats["parsed"],
                "ls_error": ls_error,
            }

    async def _background_sync_loop() -> None:
        last_deep_ts = 0.0
        # 1. Instant fast sync on boot (~0.7s) so fresh state is available immediately
        try:
            await quick_sync(force=True)
        except Exception:
            pass
        # 2. One initial deep sync in background without blocking foreground quick_sync
        try:
            await deep_sync(max_pages=4)
            last_deep_ts = time.monotonic()
        except Exception:
            pass

        while True:
            await asyncio.sleep(30)
            try:
                now = time.monotonic()
                if (now - last_deep_ts) >= 300.0:
                    await deep_sync(max_pages=3)
                    last_deep_ts = time.monotonic()
                else:
                    await quick_sync(force=False)
            except Exception:
                pass

    def _cleanup_subagent_unread() -> int:
        def _is_phantom(n: dict[str, Any]) -> bool:
            cid = str(n.get("conversation_id") or "").strip()
            if cid:
                conv = store.get_conversation(cid)
                if conv and conv.get("parent_conversation_id"):
                    return True
            if n.get("title") == "(未命名会话)" and not n.get("project_name"):
                return True
            return False

        return events.mark_read_where(_is_phantom)

    async def _is_subagent_conversation(
        cid: str, conv: Optional[dict[str, Any]] = None
    ) -> tuple[bool, Optional[dict[str, Any]]]:
        if not cid:
            return False, conv
        cur = conv if conv is not None else await asyncio.to_thread(store.get_conversation, cid)
        if cur and cur.get("parent_conversation_id"):
            return True, cur
        needs_live = cur is None or (
            not cur.get("parent_conversation_id")
            and (not cur.get("project_id") or cur.get("title") in ("", "(未命名会话)"))
        )
        if needs_live:
            try:
                live = await bridge.get_conversation_live(cid)
                if isinstance(live, dict) and live.get("id"):
                    await asyncio.to_thread(store.merge_live_conversations, [live])
                    cur = await asyncio.to_thread(store.get_conversation, cid)
                    meta = live.get("metadata") or {}
                    if meta.get("parentConversationId"):
                        return True, cur
            except Exception:
                pass
        if cur and cur.get("parent_conversation_id"):
            return True, cur
        return False, cur

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Sync projects synchronously (<10ms) and kick off conversation indexing in background
        try:
            await asyncio.to_thread(store.sync_projects)
            await asyncio.to_thread(_cleanup_subagent_unread)
        except Exception:
            pass
        task = asyncio.create_task(_background_sync_loop())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="Antigravity Mobile Bridge",
        version="1.4.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.auth = auth
    app.state.store = store
    app.state.bridge = bridge
    app.state.events = events
    app.state.skills = skills_registry
    app.state.push = push_mgr
    app.state.faceid = faceid_mgr

    app.add_middleware(NonSSEGZipMiddleware, minimum_size=500, compresslevel=5)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def require_auth(raw_token: Optional[str] = Depends(extract_token)) -> dict[str, Any]:
        device = auth.verify_token(raw_token)
        if not device:
            raise HTTPException(status_code=401, detail="未授权访问，请先完成设备配对")
        return device

    # ---------- Public & Localhost-Only System Endpoints ----------

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "antigravity-mobile-bridge",
            "version": "1.4.0",
        }

    @app.post("/api/runtime/heartbeat")
    async def runtime_heartbeat(body: RuntimeHeartbeatRequest, request: Request) -> dict[str, Any]:
        """Localhost-only hook/sidecar endpoint to update live Antigravity LS address & CSRF token."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机调用")
        cfg.save_ls_credentials(body.ls_address, body.csrf_token)
        return {"ok": True, "ls_address": body.ls_address}

    @app.post("/api/hooks/stop")
    async def hook_stop_event(body: HookStopRequest, request: Request) -> dict[str, Any]:
        """Localhost-only Stop Hook receiver: refreshes transcript and pushes mobile bubble alert."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机 Hook 调用")
        if body.ls_address and body.csrf_token:
            cfg.save_ls_credentials(body.ls_address, body.csrf_token)

        cid = body.conversation_id.strip()
        title = "Antigravity 会话"
        project_name = ""
        snippet = ""

        if cid:
            is_sub, conv = await _is_subagent_conversation(cid)
            if is_sub:
                return {"ok": True, "skipped": "subagent"}
            await asyncio.to_thread(store.sync_transcripts, cid)
            if body.fully_idle:
                await asyncio.to_thread(
                    store.set_run_state, cid, "RUN_STATE_IDLE", touch_updated=True
                )
                events.broadcast_conversation_state(cid, "RUN_STATE_IDLE")
            conv = await asyncio.to_thread(store.get_conversation, cid) or conv
            if conv and conv.get("parent_conversation_id"):
                return {"ok": True, "skipped": "subagent"}
            if conv:
                title = conv.get("title") or title
                project_name = conv.get("project_name") or ""
                snippet = conv.get("summary") or ""
            # Prefer latest assistant text if available
            steps_data = await asyncio.to_thread(store.get_steps, cid, after_step=-1, limit=20)
            for s in reversed(steps_data.get("steps") or []):
                if s.get("kind") == "assistant" and s.get("content", "").strip():
                    snippet = " ".join(str(s["content"]).split())[:160]
                    break

        if body.error:
            snippet = f"执行异常：{body.error[:120]}"

        note = events.push_notification(
            conversation_id=cid,
            title=title,
            project_name=project_name,
            snippet=snippet or "任务已完成，点击查看详情",
            termination_reason=body.termination_reason,
            kind="task_error" if body.error else "task_done",
        )
        # Fire native iOS Web Push (APNs) asynchronously so lock-screen alerts arrive even when PWA is closed
        if push_mgr.subscription_count() > 0:
            push_title = f"⚠️ {title}" if body.error else f"✅ {title}"
            if project_name:
                push_title = f"{project_name} · {title}" if not body.error else f"⚠️ {project_name} · {title}"
            asyncio.create_task(
                asyncio.to_thread(
                    push_mgr.send_push,
                    title=push_title,
                    body=snippet or "任务已完成，点击查看详情",
                    url=f"/?cid={cid}" if cid else "/",
                    tag=f"agy-conv-{cid or 'global'}",
                    conversation_id=cid,
                    kind="task_error" if body.error else "task_done",
                )
            )
        return {"ok": True, "notification": note}

    @app.post("/api/hooks/activity")
    async def hook_activity_event(body: HookActivityRequest, request: Request) -> dict[str, Any]:
        """Localhost-only PreInvocation Hook: clears unread on desktop follow-up & marks running."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机 Hook 调用")
        if body.ls_address and body.csrf_token:
            cfg.save_ls_credentials(body.ls_address, body.csrf_token)

        cid = body.conversation_id.strip()
        if not cid:
            return {"ok": True, "marked_read": 0}

        is_sub, _ = await _is_subagent_conversation(cid)
        if is_sub:
            return {"ok": True, "skipped": "subagent", "marked_read": 0}

        marked = events.mark_conversation_read(cid)
        await asyncio.to_thread(
            store.set_run_state, cid, "RUN_STATE_RUNNING", touch_updated=True
        )
        events.broadcast_conversation_state(cid, "RUN_STATE_RUNNING")
        return {"ok": True, "conversation_id": cid, "marked_read": marked}

    @app.post("/api/hooks/pre-tool")
    async def hook_pre_tool_approval(body: HookPreToolRequest, request: Request) -> dict[str, Any]:
        """Localhost-only PreToolUse Hook gate: asks connected phone for Allow/Deny on risky tools."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机 Hook 调用")

        cid = body.conversation_id.strip()
        title = "Antigravity 会话"
        project_name = ""
        if cid:
            _, conv = await _is_subagent_conversation(cid)
            if conv:
                title = conv.get("title") or title
                project_name = conv.get("project_name") or ""
        if not project_name and body.workspace_name.strip():
            project_name = body.workspace_name.strip()

        # If phone is actively connected OR push-subscribed while awaiting approval, also alert via APNs
        if events.active_subscriber_count > 0 and push_mgr.subscription_count() > 0:
            asyncio.create_task(
                asyncio.to_thread(
                    push_mgr.send_push,
                    title=f"🛡️ 高危命令待确认 · {project_name or title}",
                    body=f"{body.risk_reason or '请确认命令'}: {body.command_preview[:100]}",
                    url=f"/?cid={cid}" if cid else "/",
                    tag=f"agy-approval-{cid or 'global'}",
                    conversation_id=cid,
                    kind="approval",
                )
            )

        return await events.request_approval(
            conversation_id=cid,
            conversation_title=title,
            project_name=project_name,
            tool_name=body.tool_name or "run_command",
            command_preview=body.command_preview,
            risk_reason=body.risk_reason or "高危终端命令需要手机确认",
            timeout_seconds=body.timeout_seconds,
            require_mobile_online=body.require_mobile_online,
        )

    # ---------- Global Events, Floating Bubble Notifications & Remote Approvals ----------

    @app.get("/api/events/pending")
    async def get_pending_events(_device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        unread = events.list_notifications(only_unread=True)[:20]
        return {
            "notifications": unread,
            "unread_count": len(unread),
            "approvals": events.list_pending_approvals(),
            "online_clients": events.active_subscriber_count,
        }

    @app.get("/api/events/stream")
    async def stream_global_events(
        request: Request,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> StreamingResponse:
        """Global SSE channel for unread notifications & real-time remote approval cards."""
        q = events.subscribe()

        async def event_gen():
            try:
                init_payload = {
                    "notifications": events.list_notifications(only_unread=True)[:20],
                    "approvals": events.list_pending_approvals(),
                }
                yield f"event: init\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=10.0)
                        yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield "event: ping\ndata: {}\n\n"
            finally:
                events.unsubscribe(q)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/approvals/{approval_id}/decide")
    async def decide_approval(
        approval_id: str,
        body: ApprovalDecisionRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        ok = events.resolve_approval(approval_id, body.decision, body.reason)
        if not ok:
            raise HTTPException(status_code=404, detail="该审批单已超时或已被处理")
        return {"ok": True, "approval_id": approval_id, "decision": body.decision}

    @app.post("/api/notifications/{notification_id}/read")
    async def mark_notification_read(
        notification_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        events.mark_read(notification_id)
        return {"ok": True}

    @app.post("/api/notifications/read-conversation/{conversation_id}")
    async def mark_conversation_notifications_read(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        marked = events.mark_conversation_read(conversation_id)
        return {"ok": True, "marked": marked}

    @app.post("/api/notifications/clear")
    async def clear_all_notifications(_device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        cleared = events.clear_notifications()
        return {"ok": True, "cleared": cleared}

    @app.get("/api/auth/pair-info")
    async def get_pair_info(
        request: Request,
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Localhost-only pairing info (PIN + QR payload + LAN URLs) for Mac setup."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="配对二维码仅限 Mac 本机查看")
        pairing = auth.get_active_pairing(force_new=refresh)
        lan_ip = detect_lan_ipv4()
        return {
            "pin": pairing["pin"],
            "qr_secret": pairing["qr_secret"],
            "expires_at": pairing["expires_at"],
            "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
            "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
        }

    @app.get("/api/auth/pair-qr.svg")
    async def get_pair_qr_svg(
        request: Request,
        base_url: Optional[str] = Query(default=None),
    ) -> Response:
        """Localhost-only SVG QR code for phone pairing."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限 Mac 本机访问")
        pairing = auth.get_active_pairing()
        target_base = (base_url or f"http://{cfg.bonjour_host}:{cfg.port}").rstrip("/")
        pair_url = f"{target_base}/?pair={pairing['qr_secret']}"
        buf = io.BytesIO()
        segno.make(pair_url, error="m").save(buf, kind="svg", scale=6, border=2)
        return Response(content=buf.getvalue(), media_type="image/svg+xml")

    # ---------- Authentication ----------

    @app.post("/api/auth/pair")
    async def pair_device(body: PairRequest) -> dict[str, Any]:
        return auth.pair_device(
            pin=body.pin,
            qr_secret=body.qr_secret,
            device_name=body.device_name,
        )

    @app.get("/api/auth/me")
    async def auth_me(device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        return {"device": device, "paired_devices": auth.list_devices()}

    @app.post("/api/auth/revoke-all")
    async def revoke_all_devices(
        request: Request,
        raw_token: Optional[str] = Depends(extract_token),
    ) -> dict[str, Any]:
        if not is_localhost_request(request) and not auth.verify_token(raw_token):
            raise HTTPException(status_code=401, detail="未授权操作")
        revoked = auth.revoke_all()
        return {"ok": True, "revoked_count": revoked}

    # ---------- System Status, Projects & Models ----------

    @app.get("/api/system/status")
    async def system_status(_device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        ls_status = await bridge.check_ls_status()
        lan_ip = detect_lan_ipv4()
        counts = await asyncio.to_thread(store.get_counts)
        return {
            "hostname": cfg.local_hostname,
            "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
            "lan_ip": lan_ip or "",
            "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
            "desktop_bridge": ls_status,
            "counts": counts,
        }

    @app.post("/api/system/sync")
    async def trigger_sync(
        deep: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        if deep:
            return await deep_sync(max_pages=3)
        return await quick_sync(force=True)

    @app.get("/api/projects")
    async def list_projects(_device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        projects = await asyncio.to_thread(store.list_projects)
        return {"projects": projects}

    @app.get("/api/projects/grouped")
    async def list_projects_grouped(
        per_project: int = Query(default=3, ge=1, le=20),
        q: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Return Antigravity-style vertical project groups with latest N conversations each."""
        if refresh:
            await quick_sync(force=True)
        groups = await asyncio.to_thread(
            store.list_grouped_by_project,
            per_project=per_project,
            query=q,
        )
        return {"groups": groups, "project_count": len(groups)}

    @app.get("/api/models")
    async def list_models(
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        models = await bridge.list_models(force_refresh=refresh)
        return {"models": models}

    @app.get("/api/skills")
    async def list_skills(
        project_id: Optional[str] = Query(default=None),
        conversation_id: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """List desktop Antigravity skills (project workspace + user global + plugins + builtin)."""
        target_pid = (project_id or "").strip()
        if not target_pid and conversation_id:
            conv = await asyncio.to_thread(store.get_conversation, conversation_id)
            if conv:
                target_pid = str(conv.get("project_id") or "")
        project_folder = ""
        if target_pid:
            proj = await asyncio.to_thread(store.get_project, target_pid)
            if proj:
                project_folder = str(proj.get("primary_folder") or "")
        items = await asyncio.to_thread(
            skills_registry.list_skills,
            project_folder=project_folder,
            force_refresh=refresh,
        )
        return {"skills": items, "count": len(items), "project_folder": project_folder}

    # ---------- Native iOS Web Push (APNs via VAPID) ----------

    @app.get("/api/push/config")
    async def get_push_config(
        endpoint: Optional[str] = Query(default=None),
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        return {
            "supported": True,
            "vapid_public_key": push_mgr.vapid_public_key,
            "subscribed": push_mgr.is_device_subscribed(device["device_id"], endpoint=endpoint),
            "subscription_count": push_mgr.subscription_count(),
        }

    @app.post("/api/push/subscribe")
    async def subscribe_push(
        body: PushSubscribeRequest,
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        try:
            return push_mgr.subscribe(
                device_id=device["device_id"],
                device_name=device["name"],
                endpoint=body.endpoint,
                p256dh=body.keys.p256dh,
                auth=body.keys.auth,
                user_agent=request.headers.get("user-agent", ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/push/unsubscribe")
    async def unsubscribe_push(
        body: PushUnsubscribeRequest,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        return push_mgr.unsubscribe(device_id=device["device_id"], endpoint=body.endpoint)

    @app.post("/api/push/test")
    async def test_push(device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        if not push_mgr.is_device_subscribed(device["device_id"]):
            raise HTTPException(status_code=400, detail="当前手机尚未开启系统推送订阅")
        result = await asyncio.to_thread(
            push_mgr.send_push,
            title="Antigravity 手机遥控台",
            body="系统通知通道测试成功！此后 Mac 完成任务或需审批将直推本机锁屏。",
            url="/",
            tag="agy-test-push",
            kind="test",
            target_device_id=device["device_id"],
        )
        return {"ok": result.get("sent", 0) > 0, **result}

    # ---------- iPhone Face ID / Touch ID App Lock (WebAuthn) ----------

    @app.get("/api/auth/faceid/status")
    async def faceid_status(
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, _ = resolve_webauthn_rp(request)
        return faceid_mgr.status(device["device_id"], rp_id)

    @app.post("/api/auth/faceid/register/options")
    async def faceid_register_options(
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, _ = resolve_webauthn_rp(request)
        return faceid_mgr.begin_register(
            device_id=device["device_id"],
            device_name=device["name"],
            rp_id=rp_id,
        )

    @app.post("/api/auth/faceid/register/verify")
    async def faceid_register_verify(
        body: WebAuthnCredentialRequest,
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, origin = resolve_webauthn_rp(request)
        return faceid_mgr.finish_register(
            device_id=device["device_id"],
            device_name=device["name"],
            rp_id=rp_id,
            origin=origin,
            credential=body.credential,
        )

    @app.post("/api/auth/faceid/auth/options")
    async def faceid_auth_options(
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, _ = resolve_webauthn_rp(request)
        return faceid_mgr.begin_auth(device_id=device["device_id"], rp_id=rp_id)

    @app.post("/api/auth/faceid/auth/verify")
    async def faceid_auth_verify(
        body: WebAuthnCredentialRequest,
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, origin = resolve_webauthn_rp(request)
        return faceid_mgr.finish_auth(
            device_id=device["device_id"],
            rp_id=rp_id,
            origin=origin,
            credential=body.credential,
        )

    @app.post("/api/auth/faceid/unlock-pin")
    async def faceid_unlock_pin(
        body: PinUnlockRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        if not auth.verify_active_pin(body.pin):
            raise HTTPException(status_code=401, detail="6 位 PIN 码无效或已过期，请在 Mac 端刷新")
        return {"ok": True}

    @app.delete("/api/auth/faceid")
    async def faceid_disable(
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        rp_id, _ = resolve_webauthn_rp(request)
        return faceid_mgr.disable(device_id=device["device_id"], rp_id=rp_id)

    # ---------- Conversations & Context Panel ----------

    @app.get("/api/conversations")
    async def list_conversations(
        project_id: Optional[str] = Query(default=None),
        q: Optional[str] = Query(default=None),
        run_state: Optional[str] = Query(default=None),
        include_archived: bool = Query(default=False),
        refresh: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        if refresh:
            await quick_sync(force=True)
        items = await asyncio.to_thread(
            store.list_conversations,
            project_id=project_id,
            query=q,
            run_state=run_state,
            include_archived=include_archived,
            limit=limit,
            offset=offset,
        )
        return {"conversations": items, "count": len(items)}

    @app.post("/api/conversations")
    async def create_conversation(
        body: CreateConversationRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        attachments: list[dict[str, Any]] = []
        for aid in body.attachment_ids:
            rec = await asyncio.to_thread(store.get_attachment_record, aid)
            if rec:
                attachments.append(rec)

        final_prompt = build_prompt_with_attachments(body.prompt, attachments)
        try:
            conv = await bridge.create_conversation(
                prompt_text=final_prompt,
                project_id=body.project_id,
                title=body.title,
                model=body.model,
            )
        except DesktopBridgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        await asyncio.to_thread(store.merge_live_conversations, [conv])
        cid = str(conv.get("id") or "")
        if cid:
            if final_prompt:
                await asyncio.to_thread(
                    store.set_run_state, cid, "RUN_STATE_RUNNING", touch_updated=True
                )
            await asyncio.to_thread(store.sync_transcripts, cid)
        saved_conv = await asyncio.to_thread(store.get_conversation, cid) if cid else None
        result_conv: dict[str, Any] = dict(saved_conv) if saved_conv else dict(conv)
        if not result_conv.get("title") or result_conv.get("title") == "(未命名会话)":
            fallback = (body.title or body.prompt or "").strip().splitlines()[0][:36] if (body.title or body.prompt) else ""
            if fallback:
                result_conv["title"] = fallback
        if final_prompt and result_conv.get("run_state") != "RUN_STATE_RUNNING":
            result_conv["run_state"] = "RUN_STATE_RUNNING"
        return {
            "conversation": result_conv,
            "raw": conv,
            "attached_count": len(attachments),
        }

    @app.get("/api/conversations/{conversation_id}")
    async def get_conversation(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        # Refresh live state + transcript for this single conversation (fast, <20ms)
        try:
            live = await bridge.get_conversation_live(conversation_id)
            if isinstance(live, dict) and live.get("id"):
                await asyncio.to_thread(store.merge_live_conversations, [live])
        except Exception:
            pass
        await asyncio.to_thread(store.sync_transcripts, conversation_id)
        conv = await asyncio.to_thread(store.get_conversation, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="未找到该会话")
        return {"conversation": conv}

    @app.patch("/api/conversations/{conversation_id}")
    async def patch_conversation(
        conversation_id: str,
        body: UpdateConversationRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        annotations = body.model_dump(exclude_none=True)
        if not annotations:
            raise HTTPException(status_code=400, detail="没有需要更新的字段")
        try:
            updated = await bridge.update_conversation(conversation_id, annotations)
        except DesktopBridgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        conv_obj = updated.get("conversation") if isinstance(updated, dict) and isinstance(updated.get("conversation"), dict) else updated
        if isinstance(conv_obj, dict) and conv_obj.get("id"):
            await asyncio.to_thread(store.merge_live_conversations, [conv_obj])
        await asyncio.to_thread(store.update_conversation_annotations, conversation_id, annotations)
        if annotations.get("archived"):
            events.mark_conversation_read(conversation_id)
        return {"conversation": await asyncio.to_thread(store.get_conversation, conversation_id) or conv_obj}

    @app.get("/api/conversations/{conversation_id}/steps")
    async def get_conversation_steps(
        conversation_id: str,
        after_step: int = Query(default=-1),
        limit: int = Query(default=200, ge=1, le=1000),
        include_full: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Incremental step sync endpoint powering <0.3s mobile resume after switching apps."""
        events.mark_conversation_read(conversation_id)
        payload = await asyncio.to_thread(
            store.get_steps,
            conversation_id,
            after_step=after_step,
            limit=limit,
            include_full=include_full,
        )
        run_state = "RUN_STATE_IDLE"
        cached_conv = await asyncio.to_thread(store.get_conversation, conversation_id)
        if cached_conv:
            run_state = cached_conv.get("run_state", run_state)
        try:
            # Hard 450ms cap: never let a busy Desktop LS stall mobile chat opening!
            live = await bridge.get_conversation_live(conversation_id, timeout=0.45)
            live_state = str((live.get("state") or {}).get("runState") or "")
            if live_state:
                run_state = live_state
                await asyncio.to_thread(store.set_run_state, conversation_id, run_state)
        except Exception:
            pass
        payload["run_state"] = run_state
        return payload

    @app.get("/api/conversations/{conversation_id}/stream")
    async def stream_conversation_steps(
        conversation_id: str,
        request: Request,
        after_step: int = Query(default=-1),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> StreamingResponse:
        """Real-time SSE stream pushing new transcript steps, live runState, and context updates."""
        t_path = (
            cfg.brain_dir
            / conversation_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )

        async def event_gen():
            cursor = after_step
            last_run_state = ""
            last_ctx_sig = ""
            last_act_sig = ""
            last_file_sig: tuple[int, int] = (-1, -1)
            cached_ctx: dict[str, Any] = {}
            cached_mod_files: list[dict[str, Any]] = []
            cached_live_activity: Any = None
            ticks = 0
            while True:
                if await request.is_disconnected():
                    break

                # Fast stat() check: skip full JSONL re-parsing when file on disk is unchanged
                try:
                    st = t_path.stat()
                    file_sig = (st.st_mtime_ns, st.st_size)
                except OSError:
                    file_sig = (0, 0)

                steps: list[dict[str, Any]] = []
                latest_idx = cursor
                ctx = cached_ctx
                mod_files = cached_mod_files
                live_activity = cached_live_activity

                if file_sig != last_file_sig:
                    data = await asyncio.to_thread(
                        store.get_steps, conversation_id, after_step=cursor, limit=100
                    )
                    last_file_sig = file_sig
                    steps = data["steps"]
                    latest_idx = int(data["latest_step_index"])
                    ctx = data["context"]
                    mod_files = data["modified_files"]
                    live_activity = data.get("live_activity")
                    cached_ctx = ctx
                    cached_mod_files = mod_files
                    cached_live_activity = live_activity

                # Poll live runState every ~2.0s (every 5 ticks) with short 1.5s timeout
                run_state = last_run_state or "RUN_STATE_IDLE"
                if ticks % 5 == 0:
                    try:
                        live = await bridge.get_conversation_live(conversation_id, timeout=1.5)
                        run_state = str((live.get("state") or {}).get("runState") or run_state)
                        if run_state != last_run_state:
                            await asyncio.to_thread(store.set_run_state, conversation_id, run_state)
                    except Exception:
                        pass

                ctx_sig = json.dumps(ctx, sort_keys=True)
                act_sig = json.dumps(live_activity, sort_keys=True, ensure_ascii=False)
                if (
                    steps
                    or run_state != last_run_state
                    or ctx_sig != last_ctx_sig
                    or act_sig != last_act_sig
                ):
                    cursor = max(cursor, latest_idx)
                    last_run_state = run_state
                    last_ctx_sig = ctx_sig
                    last_act_sig = act_sig
                    event_payload = {
                        "conversation_id": conversation_id,
                        "steps": steps,
                        "latest_step_index": cursor,
                        "run_state": run_state,
                        "context": ctx,
                        "modified_files": mod_files,
                        "live_activity": live_activity,
                    }
                    yield f"event: update\ndata: {json.dumps(event_payload, ensure_ascii=False)}\n\n"
                elif ticks % 25 == 0:
                    # Explicit heartbeat event every ~10s so mobile detects Wi-Fi <-> 5G silent stalls
                    yield "event: ping\ndata: {}\n\n"

                ticks += 1
                await asyncio.sleep(0.4)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/conversations/{conversation_id}/messages")
    async def send_message(
        conversation_id: str,
        body: SendMessageRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Send a follow-up message (with optional uploaded attachments) to a desktop conversation."""
        attachments: list[dict[str, Any]] = []
        for aid in body.attachment_ids:
            rec = await asyncio.to_thread(store.get_attachment_record, aid)
            if rec:
                attachments.append(rec)

        final_prompt = build_prompt_with_attachments(body.content, attachments)
        if not final_prompt:
            raise HTTPException(status_code=400, detail="消息内容与附件不能同时为空")

        try:
            res = await bridge.send_message(
                conversation_id, final_prompt, title=body.title
            )
        except DesktopBridgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "attached_count": len(attachments),
            "bridge_result": res,
        }

    @app.post("/api/conversations/{conversation_id}/compact")
    async def compact_conversation(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Request context compaction inside an active desktop conversation."""
        try:
            res = await bridge.send_message(conversation_id, "/compact")
        except DesktopBridgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"ok": True, "conversation_id": conversation_id, "bridge_result": res}

    @app.get("/api/conversations/{conversation_id}/files")
    async def get_conversation_files(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        steps_data = await asyncio.to_thread(store.get_steps, conversation_id, after_step=-1, limit=1)
        conv = await asyncio.to_thread(store.get_conversation, conversation_id)
        git_info: dict[str, Any] = {"is_git": False, "status": [], "diff": ""}
        if conv and conv.get("project_id"):
            proj = await asyncio.to_thread(store.get_project, conv["project_id"])
            if proj and proj.get("primary_folder"):
                git_info = await bridge.get_git_diff_summary(proj["primary_folder"])
        return {
            "conversation_id": conversation_id,
            "modified_files": steps_data["modified_files"],
            "git": git_info,
        }

    @app.get("/api/files/content")
    async def get_document_content(
        path: str = Query(...),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Read a whitelisted local Markdown/text document for mobile preview & one-tap copy."""
        folders: list[str] = []
        exact_paths: list[str] = []

        target_pid = project_id.strip()
        if conversation_id:
            conv = await asyncio.to_thread(store.get_conversation, conversation_id)
            if conv:
                if not target_pid:
                    target_pid = str(conv.get("project_id") or "")
                for mf in conv.get("modified_files") or []:
                    if isinstance(mf, dict) and mf.get("path"):
                        exact_paths.append(str(mf["path"]))

        if target_pid:
            proj = await asyncio.to_thread(store.get_project, target_pid)
            if proj:
                if proj.get("primary_folder"):
                    folders.append(str(proj["primary_folder"]))
                for fld in proj.get("folders") or []:
                    if fld:
                        folders.append(str(fld))

        return await asyncio.to_thread(
            read_safe_document,
            path,
            settings=cfg,
            conversation_id=conversation_id,
            project_folders=folders,
            allowed_exact_paths=exact_paths,
        )

    # ---------- Multi-modal Attachments & Media Thumbnails ----------

    @app.post("/api/attachments/upload")
    async def upload_attachments(
        files: list[UploadFile] = File(...),
        project_id: str = Form(default=""),
        conversation_id: str = Form(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        target_project_id = project_id
        if not target_project_id and conversation_id:
            conv = await asyncio.to_thread(store.get_conversation, conversation_id)
            if conv:
                target_project_id = conv.get("project_id", "")

        project_folder = ""
        if target_project_id:
            proj = await asyncio.to_thread(store.get_project, target_project_id)
            if proj:
                project_folder = proj.get("primary_folder", "")

        saved_list: list[dict[str, Any]] = []
        for f in files:
            rec = await save_uploaded_file(
                f,
                settings=cfg,
                project_folder=project_folder,
                project_id=target_project_id,
                conversation_id=conversation_id,
            )
            await asyncio.to_thread(store.save_attachment_record, rec)
            saved_list.append(
                {
                    "id": rec["id"],
                    "filename": rec["filename"],
                    "stored_path": rec["stored_path"],
                    "mime_type": rec["mime_type"],
                    "size_bytes": rec["size_bytes"],
                    "has_thumb": bool(rec["thumb_path"]),
                    "thumb_url": f"/api/attachments/{rec['id']}/thumb" if rec["thumb_path"] else "",
                    "raw_url": f"/api/attachments/{rec['id']}/raw",
                }
            )
        return {"attachments": saved_list}

    @app.get("/api/attachments/{attachment_id}/thumb")
    async def get_attachment_thumb(
        attachment_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> FileResponse:
        rec = await asyncio.to_thread(store.get_attachment_record, attachment_id)
        if not rec or not rec.get("thumb_path"):
            raise HTTPException(status_code=404, detail="缩略图不存在")
        p = Path(rec["thumb_path"])
        if not p.exists():
            raise HTTPException(status_code=404, detail="缩略图文件已被清理")
        return FileResponse(p, media_type="image/jpeg")

    @app.get("/api/attachments/{attachment_id}/raw")
    async def get_attachment_raw(
        attachment_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> FileResponse:
        rec = await asyncio.to_thread(store.get_attachment_record, attachment_id)
        if not rec:
            raise HTTPException(status_code=404, detail="附件不存在")
        p = Path(rec["stored_path"])
        if not p.exists():
            raise HTTPException(status_code=404, detail="附件文件不存在")
        return FileResponse(p, media_type=rec.get("mime_type") or "application/octet-stream")

    @app.get("/api/media/file")
    async def get_media_by_path(
        path: str = Query(...),
        thumb: bool = Query(default=True),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> FileResponse:
        """Serve verified conversation media (`.mobile-inbox/` or `.user_uploaded/`) with 5G thumbnails."""
        resolved = Path(path).expanduser().resolve()
        s = str(resolved)
        allowed = (
            "/.mobile-inbox/" in s
            or (
                s.startswith(str(cfg.brain_dir.resolve()))
                and "/.user_uploaded/" in s
            )
            or s.startswith(str(cfg.fallback_inbox_dir.resolve()))
        )
        if not allowed or not resolved.is_file():
            raise HTTPException(status_code=404, detail="图片或附件不可访问")

        mime = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        if thumb and mime.startswith("image/"):
            key = hashlib.sha256(f"{s}:{resolved.stat().st_mtime_ns}".encode()).hexdigest()[:20]
            thumb_file = cfg.thumbs_dir / f"m_{key}.jpg"
            if not thumb_file.exists():
                def _make_thumb() -> bool:
                    try:
                        with Image.open(resolved) as img:
                            img = ImageOps.exif_transpose(img)
                            if img.mode not in ("RGB", "L"):
                                img = img.convert("RGB")
                            img.thumbnail((640, 640), Image.Resampling.LANCZOS)
                            thumb_file.parent.mkdir(parents=True, exist_ok=True)
                            img.save(thumb_file, format="JPEG", quality=82, optimize=True)
                        return True
                    except Exception:
                        return False

                if await asyncio.to_thread(_make_thumb):
                    return FileResponse(
                        thumb_file,
                        media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"},
                    )
            else:
                return FileResponse(
                    thumb_file,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )

        return FileResponse(
            resolved,
            media_type=mime,
            headers={"Cache-Control": "private, max-age=3600"},
        )

    # ---------- Static Mobile PWA Hosting (Single-Origin LAN + 5G Tunnel) ----------
    web_dist = PROJECT_ROOT / "web" / "dist"

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_pwa(full_path: str) -> Response:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if not web_dist.exists():
            raise HTTPException(
                status_code=503,
                detail="前端 PWA 尚未构建，请先在 web/ 目录执行 pnpm build",
            )

        rel = full_path.lstrip("/")
        no_store_headers = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
        if rel:
            candidate = (web_dist / rel).resolve()
            if str(candidate).startswith(str(web_dist.resolve())) and candidate.is_file():
                headers = {}
                if rel.startswith("assets/"):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif rel in ("sw.js", "manifest.webmanifest"):
                    headers = no_store_headers
                return FileResponse(candidate, headers=headers)

        index_file = web_dist / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=503, detail="web/dist/index.html 缺失")
        return FileResponse(
            index_file,
            headers=no_store_headers,
        )

    return app


app = create_app()
