"""FastAPI backend for Antigravity Mobile Bridge (Stage 1 Core Engine)."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import segno
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.adapters.codex_bridge import CodexBridge, CodexBridgeError
from app.adapters.desktop_bridge import DesktopBridge, DesktopBridgeError
from app.attachments import (
    build_prompt_with_attachments,
    register_existing_attachment,
    save_uploaded_file,
)
from app.auth import AuthManager, extract_token, is_localhost_request
from app.config import PROJECT_ROOT, Settings, detect_lan_ipv4, load_settings
from app.docs_reader import _is_within, read_safe_document, resolve_authorized_path
from app.events import EventHub
from app.indexer.codex_store import CodexStoreReader
from app.indexer.store import ConversationIndexStore, extract_parent_conversation_id
from app.json_fast import FastJSONResponse, dumps_bytes, dumps_str
from app.media_preview import (
    PreviewTicketManager,
    build_content_disposition,
    build_file_info,
    classify_file_kind,
    ensure_heic_jpeg,
    ensure_image_thumbnail,
    ensure_video_thumbnail,
    extract_first_video_path_from_text,
    guess_mime_type,
    render_pdf_page,
)
from app.push import WebPushManager
from app.skills import SkillRegistry
from app.subagent_tracker import SubagentTracker
from app.video_stream import VideoTranscodeManager, build_capped_range_response
from app.watchers import ConversationStreamHub, KQueueWatcher
from app.webauthn_lock import FaceIdLockManager, resolve_webauthn_rp


# ---------- Pydantic Request Schemas ----------

class PairRequest(BaseModel):
    pin: Optional[str] = None
    qr_secret: Optional[str] = None
    device_name: str = Field(default="iPhone", max_length=64)


class CreateConversationRequest(BaseModel):
    engine: str = Field(default="antigravity", pattern="^(antigravity|codex)$")
    project_id: Optional[str] = None
    cwd: Optional[str] = None
    title: Optional[str] = None
    model: Optional[str] = None
    reasoning_effort: Optional[str] = None
    approval_policy: Optional[str] = None
    prompt: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    client_id: Optional[str] = Field(default=None, max_length=160)


class SendMessageRequest(BaseModel):
    content: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    title: Optional[str] = None
    model: Optional[str] = None
    reasoning_effort: Optional[str] = None
    approval_policy: Optional[str] = None
    client_id: Optional[str] = Field(default=None, max_length=160)


class ReattachFilesRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)
    conversation_id: str = ""
    project_id: str = ""


class UpdateConversationRequest(BaseModel):
    title: Optional[str] = None
    pinned: Optional[bool] = None
    starred: Optional[bool] = None
    archived: Optional[bool] = None
    approval_mode: Optional[str] = None
    reasoning_effort: Optional[str] = None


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


class HookAskQuestionRequest(BaseModel):
    conversation_id: str = ""
    workspace_name: str = ""
    questions: list[dict[str, Any]] = Field(default_factory=list)
    timeout_seconds: int = Field(default=110, ge=10, le=180)
    require_mobile_online: bool = True


class QuestionAnswerRequest(BaseModel):
    answers: dict[str, list[str]] = Field(default_factory=dict)
    cancelled: bool = False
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


class PreviewTicketRequest(BaseModel):
    path: str = Field(min_length=1)
    conversation_id: str = ""
    project_id: str = ""
    mode: str = Field(default="auto", pattern="^(auto|html|raw)$")


class VideoHlsRequest(BaseModel):
    path: str = Field(min_length=1)
    conversation_id: str = ""
    project_id: str = ""


class VideoOpenRequest(BaseModel):
    path: str = Field(min_length=1)
    conversation_id: str = ""
    project_id: str = ""
    prefer_hls: bool = True


class NonSSEGZipMiddleware:
    """Apply GZip compression to JSON/static responses while bypassing SSE & binary range streams."""

    _BYPASS_PREFIXES = (
        "/api/files/raw",
        "/api/files/pdf/",
        "/api/files/video/",
        "/api/media/file",
        "/api/attachments/",
        "/api/preview/",
    )

    def __init__(self, app: Any, minimum_size: int = 500, compresslevel: int = 5) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = str(scope.get("path") or "")
            if not path.endswith("/stream") and not path.startswith(self._BYPASS_PREFIXES):
                ae_parts = [
                    v.decode("latin-1", errors="ignore")
                    for k, v in (scope.get("headers") or ())
                    if k.lower() == b"accept-encoding"
                ]
                if _accepts_encoding(", ".join(ae_parts), "gzip"):
                    await self.gzip(scope, receive, send)
                    return
        await self.app(scope, receive, send)


_PBTXT_TS_BLOCK_RE = re.compile(r"([a-z_]+)\s*:\s*\{([^}]*)\}")
_PBTXT_SECONDS_RE = re.compile(r"\bseconds\s*:\s*(\d+)")
_PBTXT_NANOS_RE = re.compile(r"\bnanos\s*:\s*(\d+)")
_PBTXT_ARCHIVED_RE = re.compile(r"\barchived\s*:\s*true\b")


def _parse_desktop_annotation_state(text: str) -> tuple[Optional[float], bool, Optional[float]]:
    """Parse read-only Antigravity Desktop annotation pbtxt into (last_user_view_ts, archived, archival_ts)."""
    view_ts: Optional[float] = None
    archival_ts: Optional[float] = None
    for field_name, block in _PBTXT_TS_BLOCK_RE.findall(text):
        if field_name not in ("last_user_view_time", "archival_status_timestamp"):
            continue
        sec_m = _PBTXT_SECONDS_RE.search(block)
        if not sec_m:
            continue
        nanos_m = _PBTXT_NANOS_RE.search(block)
        ts = int(sec_m.group(1)) + (int(nanos_m.group(1)) / 1_000_000_000.0 if nanos_m else 0.0)
        if field_name == "last_user_view_time":
            view_ts = ts
        else:
            archival_ts = ts
    archived = bool(_PBTXT_ARCHIVED_RE.search(text))
    return view_ts, archived, archival_ts


def _read_desktop_annotation_state(
    annotations_dir: Path,
    conversation_id: str,
    cache: Optional[dict[str, tuple[int, Optional[float], bool, Optional[float]]]] = None,
) -> tuple[Optional[float], bool, Optional[float]]:
    """Read-only lookup of Desktop last_user_view_time with mtime_ns caching (zero write, ~5us cached)."""
    cid = (conversation_id or "").strip()
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        return None, False, None
    pbtxt_path = annotations_dir / f"{cid}.pbtxt"
    try:
        mtime_ns = pbtxt_path.stat().st_mtime_ns
    except OSError:
        if cache is not None:
            cache.pop(cid, None)
        return None, False, None

    if cache is not None:
        cached = cache.get(cid)
        if cached is not None and cached[0] == mtime_ns:
            return cached[1], cached[2], cached[3]

    try:
        raw = pbtxt_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None, False, None

    view_ts, archived, archival_ts = _parse_desktop_annotation_state(raw)
    if cache is not None:
        if len(cache) >= 256:
            cache.clear()
        cache[cid] = (mtime_ns, view_ts, archived, archival_ts)
    return view_ts, archived, archival_ts


# ---------- App Factory ----------

def _accepts_encoding(header_val: str, encoding: str) -> bool:
    """Parse Accept-Encoding honoring explicit q=0 rejections and exact coding tokens."""
    if not header_val:
        return False
    target = encoding.lower()
    for part in header_val.split(","):
        tok = part.strip().lower()
        if not tok:
            continue
        segs = [s.strip() for s in tok.split(";")]
        if segs[0] != target:
            continue
        q_val = 1.0
        for param in segs[1:]:
            if param.startswith("q="):
                try:
                    q_val = float(param[2:].strip())
                except ValueError:
                    q_val = 0.0
        return q_val > 0.0
    return False


class _RevisionSnapshotCache:
    """Thread-safe revision-gated pre-serialized & pre-gzipped JSON response cache with ETag/304."""

    MAX_ENTRIES = 48

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[Any, ...], tuple[int, str, bytes, Optional[bytes]]] = {}

    def get_or_build(
        self,
        key: tuple[Any, ...],
        revision: int,
        request: Request,
        builder: Callable[[], Any],
    ) -> Response:
        with self._lock:
            cached = self._entries.get(key)
            use_cached = cached if (cached is not None and cached[0] >= revision) else None

        if use_cached is None:
            payload = builder()
            raw = dumps_bytes(payload)
            gz = gzip.compress(raw, compresslevel=5) if len(raw) >= 500 else None
            digest = hashlib.blake2b(raw, digest_size=8).hexdigest()
            etag = f'W/"r{revision}-{len(raw)}-{digest}"'
            built = (revision, etag, raw, gz)
            with self._lock:
                cur = self._entries.get(key)
                if cur is not None and cur[0] > revision:
                    use_cached = cur
                else:
                    if len(self._entries) >= self.MAX_ENTRIES and key not in self._entries:
                        self._entries.clear()
                    self._entries[key] = built
                    use_cached = built

        _rev, etag, raw, gz = use_cached
        inm = (request.headers.get("if-none-match") or "").strip()
        if inm and (inm == etag or etag in inm):
            return Response(
                status_code=304,
                headers={"ETag": etag, "Cache-Control": "private, no-cache"},
            )
        ae = request.headers.get("accept-encoding") or ""
        if gz is not None and _accepts_encoding(ae, "gzip"):
            return Response(
                content=gz,
                media_type="application/json",
                headers={
                    "Content-Encoding": "gzip",
                    "Vary": "Accept-Encoding",
                    "ETag": etag,
                    "Cache-Control": "private, no-cache",
                },
            )
        return Response(
            content=raw,
            media_type="application/json",
            headers={
                "Vary": "Accept-Encoding",
                "ETag": etag,
                "Cache-Control": "private, no-cache",
            },
        )


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or load_settings()
    auth = AuthManager(cfg.auth_path)
    store = ConversationIndexStore(cfg)
    bridge = DesktopBridge(cfg)
    codex_store = CodexStoreReader(cfg)
    codex_bridge = CodexBridge(cfg, codex_store)
    events = EventHub(cfg.data_dir / "notifications.json")
    skills_registry = SkillRegistry(cfg)
    push_mgr = WebPushManager(cfg.data_dir / "webpush.json")
    faceid_mgr = FaceIdLockManager(cfg.data_dir / "webauthn.json")
    preview_tickets = PreviewTicketManager()
    video_mgr = VideoTranscodeManager(cfg.thumbs_dir)
    subagent_tracker = SubagentTracker(cfg.brain_dir, tail_engine=store.tail_engine)
    watcher = KQueueWatcher()
    snapshot_cache = _RevisionSnapshotCache()
    annotations_dir = cfg.antigravity_app_data_dir / "annotations"
    desktop_view_cache: dict[str, tuple[int, Optional[float], bool, Optional[float]]] = {}

    deep_sync_lock = asyncio.Lock()
    quick_sync_task: Optional[asyncio.Task[dict[str, Any]]] = None
    last_quick_sync_ts: float = 0.0
    last_quick_sync_result: dict[str, Any] = {}
    bg_sync_event = asyncio.Event()
    bg_deep_needed = False
    read_sync_event = asyncio.Event()
    last_ann_count: int = -1
    main_loop_ref: list[Optional[asyncio.AbstractEventLoop]] = [None]

    def _wake_event(ev: asyncio.Event) -> None:
        lp = main_loop_ref[0]
        if lp is not None and not lp.is_closed():
            try:
                lp.call_soon_threadsafe(ev.set)
                return
            except RuntimeError:
                pass
        try:
            ev.set()
        except RuntimeError:
            pass

    def _count_annotation_files() -> int:
        try:
            return sum(1 for e in annotations_dir.iterdir() if e.name.endswith(".pbtxt"))
        except OSError:
            return -1

    def _should_sync_only_existing(live_merged: int, ls_error: str) -> bool:
        if live_merged > 0:
            return True
        if ls_error:
            addr, csrf = cfg.get_ls_credentials()
            if addr and csrf and store.has_any_conversations():
                return True
        return False

    async def _run_quick_sync_once(*, page_size: int = 20) -> dict[str, Any]:
        nonlocal last_quick_sync_ts, last_quick_sync_result, bg_deep_needed
        ext_reloads_before = store.stats.get("external_db_reloads", 0)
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
        if store.stats.get("external_db_reloads", 0) > ext_reloads_before:
            bg_deep_needed = True
            _wake_event(bg_sync_event)
        only_existing = await asyncio.to_thread(_should_sync_only_existing, live_merged, ls_error)
        t_stats = await asyncio.to_thread(
            store.sync_transcripts, only_existing=only_existing
        )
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

    async def deep_sync(*, max_pages: int = 20) -> dict[str, Any]:
        """Event-driven deep historical reconcile (startup + annotation deletion + 6h fallback).
        Uses page_size=50 to avoid the LS pageSize=100 super-linear latency cliff."""
        async with deep_sync_lock:
            projects_map = await asyncio.to_thread(store.sync_projects)
            live_merged = 0
            pruned = 0
            list_was_complete = False
            ls_error = ""
            try:
                scope_tok = bridge.begin_list_completeness_scope()
                try:
                    live_items = await bridge.list_conversations_live(
                        page_size=50,
                        max_pages=max_pages,
                        include_archived=True,
                        timeout=25.0,
                    )
                    list_was_complete = bridge.last_list_was_complete
                finally:
                    bridge.end_list_completeness_scope(scope_tok)
                live_merged = await asyncio.to_thread(
                    store.merge_live_conversations, live_items, projects_map
                )
                if list_was_complete and live_items:
                    authoritative_ids = {
                        str(it.get("id") or "").strip()
                        for it in live_items
                        if isinstance(it, dict)
                        and str(it.get("id") or "").strip()
                        and not extract_parent_conversation_id(it)
                    }
                    if authoritative_ids:
                        pruned_ids = await asyncio.to_thread(
                            store.prune_non_live_conversations, authoritative_ids
                        )
                        pruned = len(pruned_ids)
                        if pruned_ids:
                            pruned_set = set(pruned_ids)
                            # Mutate EventHub strictly on the event-loop thread (fixes cross-thread queue push)
                            events.mark_read_where(
                                lambda n: str(n.get("conversation_id") or "").strip() in pruned_set
                            )
                            await _cleanup_subagent_unread_async()
            except Exception as exc:
                ls_error = str(exc)
            only_existing = await asyncio.to_thread(
                _should_sync_only_existing, live_merged, ls_error
            )
            t_stats = await asyncio.to_thread(
                store.sync_transcripts, only_existing=only_existing
            )
            return {
                "mode": "deep",
                "projects": len(projects_map),
                "live_merged": live_merged,
                "pruned_stale": pruned,
                "complete": bool(list_was_complete and not ls_error),
                "transcripts_scanned": t_stats["scanned"],
                "transcripts_parsed": t_stats["parsed"],
                "ls_error": ls_error,
            }

    async def _background_sync_loop() -> None:
        nonlocal bg_deep_needed, last_ann_count
        DEEP_FALLBACK_SEC = 21_600.0
        DEEP_RETRY_BASE_SEC = 60.0
        DEEP_RETRY_MAX_SEC = 300.0
        QUICK_FALLBACK_SEC = 300.0
        last_deep_ts = 0.0
        deep_failures = 0
        next_deep_retry_ts = 0.0

        def _record_deep_outcome(res: Optional[dict[str, Any]]) -> None:
            nonlocal last_deep_ts, deep_failures, next_deep_retry_ts
            now_mono = time.monotonic()
            if res and not res.get("ls_error") and res.get("complete"):
                deep_failures = 0
                next_deep_retry_ts = 0.0
                last_deep_ts = now_mono
                return
            # Only schedule rapid backoff retry when LS credentials exist (avoid spinning offline)
            addr, csrf = cfg.get_ls_credentials()
            if addr and csrf:
                deep_failures += 1
                delay = min(DEEP_RETRY_MAX_SEC, DEEP_RETRY_BASE_SEC * (2 ** (deep_failures - 1)))
                next_deep_retry_ts = now_mono + delay
            else:
                deep_failures = 0
                next_deep_retry_ts = 0.0
                last_deep_ts = now_mono

        # 1. Instant fast sync on boot (~0.25s) so fresh state is available immediately
        try:
            await quick_sync(force=True)
            last_ann_count = await asyncio.to_thread(_count_annotation_files)
        except Exception:
            pass
        # 2. Slight yield (1.5s) before initial deep reconcile so first foreground request is uncontended
        try:
            await asyncio.sleep(1.5)
            init_deep_res = await deep_sync(max_pages=20)
            _record_deep_outcome(init_deep_res)
            last_ann_count = await asyncio.to_thread(_count_annotation_files)
        except asyncio.CancelledError:
            raise
        except Exception:
            _record_deep_outcome(None)

        # 3. Event-driven sync loop: wakes on Hook / annotation kqueue events, 300s quick fallback,
        #    backoff retry (60s..300s) when an online deep_sync fails/is incomplete, and 6h deep fallback.
        while True:
            bg_sync_event.clear()
            wait_timeout = QUICK_FALLBACK_SEC
            if next_deep_retry_ts > 0.0:
                wait_timeout = min(wait_timeout, max(5.0, next_deep_retry_ts - time.monotonic()))
            try:
                await asyncio.wait_for(bg_sync_event.wait(), timeout=wait_timeout)
                # Coalesce rapid bursts of hook / filesystem writes
                await asyncio.sleep(1.5)
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                raise

            try:
                now = time.monotonic()
                cur_ann_count = await asyncio.to_thread(_count_annotation_files)
                if last_ann_count >= 0 and cur_ann_count >= 0 and cur_ann_count < last_ann_count:
                    bg_deep_needed = True
                if cur_ann_count >= 0:
                    last_ann_count = cur_ann_count

                retry_due = next_deep_retry_ts > 0.0 and now >= next_deep_retry_ts
                periodic_due = last_deep_ts > 0.0 and (now - last_deep_ts) >= DEEP_FALLBACK_SEC
                if bg_deep_needed or retry_due or periodic_due:
                    bg_deep_needed = False
                    deep_res = await deep_sync(max_pages=20)
                    _record_deep_outcome(deep_res)
                else:
                    await quick_sync(force=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

    def _find_phantom_unread_ids(unread_items: list[dict[str, Any]]) -> list[str]:
        ids: list[str] = []
        for n in unread_items:
            nid = str(n.get("id") or "").strip()
            if not nid:
                continue
            cid = str(n.get("conversation_id") or "").strip()
            if cid:
                conv = store.get_conversation(cid)
                if conv and conv.get("parent_conversation_id"):
                    ids.append(nid)
                    continue
            if n.get("title") == "(未命名会话)" and not n.get("project_name"):
                ids.append(nid)
        return ids

    async def _cleanup_subagent_unread_async() -> int:
        if not events.has_unread:
            return 0
        unread_snapshot = events.list_notifications(only_unread=True)
        phantom_ids = await asyncio.to_thread(_find_phantom_unread_ids, unread_snapshot)
        if not phantom_ids:
            return 0
        return events.mark_read_ids(phantom_ids)

    def _find_desktop_read_notification_ids(unread_items: list[dict[str, Any]]) -> list[str]:
        matched_ids: list[str] = []
        for n in unread_items:
            nid = str(n.get("id") or "").strip()
            cid = str(n.get("conversation_id") or "").strip()
            if not nid or not cid:
                continue
            raw_ts = n.get("created_at_ts")
            if raw_ts is not None:
                try:
                    threshold = float(raw_ts)
                except (TypeError, ValueError):
                    threshold = float(n.get("created_at") or 0) + 1.0
            else:
                # Legacy integer-only notification: require strict next-second view to avoid same-second false clear
                threshold = float(n.get("created_at") or 0) + 1.0

            view_ts, archived, archival_ts = _read_desktop_annotation_state(
                annotations_dir, cid, desktop_view_cache
            )
            if (view_ts is not None and view_ts >= threshold) or (
                archived and (archival_ts is None or archival_ts >= threshold)
            ):
                matched_ids.append(nid)
        return matched_ids

    async def _reconcile_desktop_read_notifications() -> int:
        """Clear mobile unread items already viewed/archived on Mac Desktop (read-only + event-loop SSE push)."""
        if not events.has_unread:
            return 0
        unread_snapshot = events.list_notifications(only_unread=True)
        matched_ids = await asyncio.to_thread(_find_desktop_read_notification_ids, unread_snapshot)
        if not matched_ids:
            return 0
        # Mutate EventHub & push to asyncio SSE queues strictly on the event loop thread
        return events.mark_read_ids(matched_ids)

    async def _desktop_read_sync_loop() -> None:
        """kqueue-driven desktop read sync (<5ms wakeup, 0 idle 0.5s polling; graceful fallback)."""
        unwatch_dir: Callable[[], None] = lambda: None
        dir_watched = False
        file_unwatches: dict[str, Callable[[], None]] = {}

        def _on_ann_dir_event() -> None:
            _wake_event(read_sync_event)
            _wake_event(bg_sync_event)

        def _on_ann_file_event() -> None:
            _wake_event(read_sync_event)

        def _sync_watches() -> bool:
            nonlocal unwatch_dir, dir_watched
            if not watcher.active:
                return False
            if dir_watched and (not annotations_dir.is_dir() or not watcher.is_watching(annotations_dir)):
                unwatch_dir()
                unwatch_dir = lambda: None
                dir_watched = False
            if not dir_watched and annotations_dir.is_dir():
                fn = watcher.watch(annotations_dir, _on_ann_dir_event)
                if watcher.is_watching(annotations_dir):
                    unwatch_dir = fn
                    dir_watched = True
                else:
                    fn()

            wanted_cids = {
                str(n.get("conversation_id") or "").strip()
                for n in events.list_notifications(only_unread=True)
                if str(n.get("conversation_id") or "").strip()
            }
            for stale_cid in list(file_unwatches.keys()):
                if stale_cid not in wanted_cids:
                    file_unwatches.pop(stale_cid)()
            for cid in wanted_cids:
                pbtxt = annotations_dir / f"{cid}.pbtxt"
                if cid in file_unwatches:
                    if pbtxt.is_file() and watcher.is_watching(pbtxt):
                        continue
                    file_unwatches.pop(cid)()
                if pbtxt.is_file():
                    fn = watcher.watch(pbtxt, _on_ann_file_event)
                    if watcher.is_watching(pbtxt):
                        file_unwatches[cid] = fn
                    else:
                        fn()
            return dir_watched

        try:
            while True:
                read_sync_event.clear()
                watched = _sync_watches()
                has_unread = events.has_unread
                if has_unread:
                    timeout_sec = 30.0 if watched else 0.25
                else:
                    timeout_sec = 300.0 if watched else 2.0
                try:
                    await asyncio.wait_for(read_sync_event.wait(), timeout=timeout_sec)
                except asyncio.TimeoutError:
                    pass
                try:
                    if events.has_unread:
                        await _reconcile_desktop_read_notifications()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
        finally:
            unwatch_dir()
            for fn in list(file_unwatches.values()):
                fn()
            file_unwatches.clear()

    async def _is_subagent_conversation(
        cid: str, conv: Optional[dict[str, Any]] = None
    ) -> tuple[bool, Optional[dict[str, Any]], dict[str, str]]:
        """Return (is_subagent, local_conv_row, subagent_meta{parent_id, title, started_at})."""
        if not cid:
            return False, conv, {}
        cur = conv if conv is not None else await asyncio.to_thread(store.get_conversation, cid)
        if cur and cur.get("parent_conversation_id"):
            return True, cur, {
                "parent_id": str(cur.get("parent_conversation_id") or ""),
                "title": str(cur.get("title") or cur.get("summary") or ""),
                "started_at": str(cur.get("created_at") or ""),
            }
        needs_live = cur is None or (
            not cur.get("parent_conversation_id")
            and (not cur.get("project_id") or cur.get("title") in ("", "(未命名会话)"))
        )
        if needs_live:
            try:
                live = await bridge.get_conversation_live(cid)
                if isinstance(live, dict) and live.get("id"):
                    parent_id = extract_parent_conversation_id(live)
                    if parent_id:
                        meta = live.get("metadata") or {}
                        ann = live.get("annotations") or {}
                        st = live.get("state") or {}
                        # Record parent link only if already present (so it stays hidden); never insert new subagent rows
                        if cur is not None:
                            await asyncio.to_thread(store.merge_live_conversations, [live])
                        return True, cur, {
                            "parent_id": parent_id,
                            "title": str(ann.get("title") or st.get("summary") or ""),
                            "started_at": str(meta.get("createTime") or ""),
                        }
                    await asyncio.to_thread(store.merge_live_conversations, [live])
                    cur = await asyncio.to_thread(store.get_conversation, cid)
            except Exception:
                pass
        if cur and cur.get("parent_conversation_id"):
            return True, cur, {
                "parent_id": str(cur.get("parent_conversation_id") or ""),
                "title": str(cur.get("title") or cur.get("summary") or ""),
                "started_at": str(cur.get("created_at") or ""),
            }
        return False, cur, {}

    async def _collect_active_subagents(
        parent_id: str, *, discover_from_transcript: bool = False
    ) -> list[dict[str, Any]]:
        """Return currently running subagents under `parent_id`, verifying stale entries cleanly."""
        if not parent_id:
            return []

        if discover_from_transcript:
            try:
                # Reuses TranscriptTailEngine's incremental state (zero duplicate read_jsonl!)
                candidates = await asyncio.to_thread(
                    store.get_unfinished_spawned_children, parent_id
                )
                if candidates:
                    existing_ids = {
                        item["id"]
                        for item in await asyncio.to_thread(
                            subagent_tracker.list_for_parent, parent_id
                        )
                    }
                    for cand in candidates:
                        cid = cand["child_id"]
                        if cid in existing_ids:
                            continue
                        try:
                            live = await bridge.get_conversation_live(cid, timeout=0.55)
                            if (live.get("state") or {}).get("runState") == "RUN_STATE_RUNNING":
                                ann = live.get("annotations") or {}
                                st = live.get("state") or {}
                                meta = live.get("metadata") or {}
                                await asyncio.to_thread(
                                    subagent_tracker.mark_running,
                                    parent_id=parent_id,
                                    child_id=cid,
                                    title=cand.get("role")
                                    or str(ann.get("title") or st.get("summary") or ""),
                                    model=cand.get("model") or "",
                                    started_at=str(meta.get("createTime") or cand.get("started_at") or ""),
                                )
                        except Exception:
                            continue
            except Exception:
                pass

        stale_ids = await asyncio.to_thread(subagent_tracker.get_stale_candidates, parent_id)
        for stale_cid in stale_ids:
            try:
                live = await bridge.get_conversation_live(stale_cid, timeout=0.8)
                if (live.get("state") or {}).get("runState") != "RUN_STATE_RUNNING":
                    await asyncio.to_thread(subagent_tracker.mark_stopped, stale_cid)
            except Exception:
                pass

        return await asyncio.to_thread(subagent_tracker.list_for_parent, parent_id)

    def _normalize_engine(raw: Optional[str]) -> str:
        val = (raw or "antigravity").strip().lower()
        return "codex" if val == "codex" else "antigravity"

    def _is_codex_conversation_sync(cid: str) -> bool:
        if not cid:
            return False
        if store.get_conversation(cid) is not None:
            return False
        return codex_store.has_conversation(cid)

    async def _resolve_conversation_engine(cid: str) -> str:
        if not cid:
            return "antigravity"
        return "codex" if await asyncio.to_thread(_is_codex_conversation_sync, cid) else "antigravity"

    def _resolve_watch_path(cid: str) -> Path:
        if _is_codex_conversation_sync(cid):
            wal = Path(f"{codex_store.history_db_path}-wal")
            return wal if wal.exists() else codex_store.history_db_path
        return cfg.brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"

    def _read_steps_delta_any(cid: str, cur: int, slim: bool, inc_th: bool) -> dict[str, Any]:
        if _is_codex_conversation_sync(cid):
            return codex_store.get_steps(
                cid, after_step=cur, limit=100, slim=slim, include_thinking=inc_th
            )
        return store.get_steps(
            cid, after_step=cur, limit=100, slim=slim, include_thinking=inc_th
        )

    async def _fetch_live_run_state(cid: str, current_state: str) -> str:
        if await _resolve_conversation_engine(cid) == "codex":
            live_snap = codex_bridge.get_live_state_snapshot(cid)
            if live_snap and live_snap.get("run_state"):
                return str(live_snap["run_state"])
            conv = await asyncio.to_thread(codex_store.get_conversation, cid)
            return str((conv or {}).get("run_state") or "RUN_STATE_IDLE")
        run_state = current_state or "RUN_STATE_IDLE"
        try:
            live = await bridge.get_conversation_live(cid, timeout=1.5)
            live_state = str((live.get("state") or {}).get("runState") or run_state)
            if live_state == "RUN_STATE_RUNNING" and events.is_stop_requested(cid):
                live_state = "RUN_STATE_CANCELLING"
            elif live_state == "RUN_STATE_IDLE" and events.is_stop_requested(cid):
                events.clear_stop(cid, min_age_seconds=2.0)
            if live_state != current_state:
                await asyncio.to_thread(store.set_run_state, cid, live_state)
            return live_state
        except Exception:
            return run_state

    async def _collect_active_subagents_any(
        parent_id: str, *, discover_from_transcript: bool = False
    ) -> list[dict[str, Any]]:
        if await _resolve_conversation_engine(parent_id) == "codex":
            return await asyncio.to_thread(codex_store.get_active_subagents, parent_id)
        return await _collect_active_subagents(
            parent_id, discover_from_transcript=discover_from_transcript
        )

    def _apply_stop_override(cid: str, state: str) -> str:
        if state == "RUN_STATE_RUNNING" and events.is_stop_requested(cid):
            return "RUN_STATE_CANCELLING"
        return state

    def _on_stream_new_steps(cid: str, steps: list[dict[str, Any]]) -> None:
        for st_item in reversed(steps):
            if st_item.get("kind") == "assistant" and st_item.get("content"):
                first_vid = extract_first_video_path_from_text(str(st_item["content"]))
                if first_vid:
                    asyncio.create_task(_maybe_prewarm_video_path(first_vid, cid))
                break

    stream_hub = ConversationStreamHub(
        brain_dir=cfg.brain_dir,
        watcher=watcher,
        read_steps_delta=_read_steps_delta_any,
        fetch_run_state=_fetch_live_run_state,
        apply_stop_override=_apply_stop_override,
        collect_subagents=_collect_active_subagents_any,
        on_new_steps=_on_stream_new_steps,
        resolve_watch_path=_resolve_watch_path,
    )

    async def _on_codex_turn_completed(thread_id: str, status: str, snippet: str) -> None:
        conv = await asyncio.to_thread(codex_store.get_conversation, thread_id)
        title = str((conv or {}).get("title") or "Codex 会话")
        proj = str((conv or {}).get("project_name") or "")
        is_err = status in ("failed", "error")
        term = "ERROR" if is_err else ("INTERRUPTED" if status == "interrupted" else "COMPLETED")
        msg_snippet = snippet or ("执行已中止" if status == "interrupted" else "Codex 任务已完成")
        events.push_notification(
            conversation_id=thread_id,
            title=title,
            project_name=proj,
            snippet=msg_snippet,
            termination_reason=term,
            kind="task_error" if is_err else "task_done",
            engine="codex",
        )
        if push_mgr.subscription_count() > 0:
            push_title = f"[Codex] {'执行异常' if is_err else '任务完成'} · {title[:26]}"
            await asyncio.to_thread(
                push_mgr.send_push,
                title=push_title,
                body=msg_snippet[:140],
                url=f"/?c={thread_id}",
                tag=f"codex-done-{thread_id[:12]}",
                kind="task_error" if is_err else "task_done",
            )

    async def _on_codex_approval_request(req: dict[str, Any]) -> dict[str, Any]:
        cid = str(req.get("conversation_id") or "")
        conv = await asyncio.to_thread(codex_store.get_conversation, cid) if cid else None
        title = str((conv or {}).get("title") or "Codex 会话")
        proj = str((conv or {}).get("project_name") or "")
        tool_name = str(req.get("tool_name") or "Codex 操作")
        preview = str(req.get("command_preview") or "")
        reason = str(req.get("risk_reason") or "需要手机端确认")
        if push_mgr.subscription_count() > 0:
            await asyncio.to_thread(
                push_mgr.send_push,
                title=f"[Codex审批] {tool_name}",
                body=(preview or reason)[:140],
                url=f"/?c={cid}" if cid else "/",
                tag=f"codex-ap-{cid[:12]}",
                kind="approval",
            )
        res = await events.request_approval(
            conversation_id=cid,
            conversation_title=title,
            project_name=proj,
            tool_name=tool_name,
            command_preview=preview,
            risk_reason=reason,
            timeout_seconds=int(req.get("timeout_seconds") or 120),
            require_mobile_online=False,
            engine="codex",
        )
        return {"approved": res.get("decision") == "allow", "raw": res}

    async def _on_codex_question_request(req: dict[str, Any]) -> dict[str, Any]:
        cid = str(req.get("conversation_id") or "")
        conv = await asyncio.to_thread(codex_store.get_conversation, cid) if cid else None
        title = str((conv or {}).get("title") or "Codex 会话")
        proj = str((conv or {}).get("project_name") or "")
        qs = req.get("questions") or []
        first_q = str(qs[0].get("question") or "需要您确认选项") if qs else "需要您确认选项"
        if push_mgr.subscription_count() > 0:
            await asyncio.to_thread(
                push_mgr.send_push,
                title=f"[Codex提问] {proj or title[:24]}",
                body=first_q[:140],
                url=f"/?cid={cid}" if cid else "/",
                tag=f"codex-q-{cid[:12]}",
                conversation_id=cid,
                kind="approval",
            )
        return await events.request_question(
            conversation_id=cid,
            conversation_title=title,
            project_name=proj,
            questions=qs,
            timeout_seconds=int(req.get("timeout_seconds") or 180),
            require_mobile_online=False,
            engine="codex",
        )

    codex_bridge.bind_callbacks(
        on_transcript_hint=stream_hub.notify_transcript_hint,
        on_conversation_state=events.broadcast_conversation_state,
        on_turn_completed=_on_codex_turn_completed,
        on_approval_request=_on_codex_approval_request,
        on_question_request=_on_codex_question_request,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        loop = asyncio.get_running_loop()
        main_loop_ref[0] = loop
        events.bind_runtime(
            loop,
            on_unread_change=lambda: _wake_event(read_sync_event),
            on_conversation_state=stream_hub.notify_conversation_state,
        )
        # Sync projects synchronously (<10ms) and kick off conversation indexing in background
        try:
            await asyncio.to_thread(store.sync_projects)
            await _cleanup_subagent_unread_async()
            await _reconcile_desktop_read_notifications()
        except Exception:
            pass
        task = asyncio.create_task(_background_sync_loop())
        read_sync_task = asyncio.create_task(_desktop_read_sync_loop())
        try:
            yield
        finally:
            task.cancel()
            read_sync_task.cancel()
            for bg_task in (task, read_sync_task):
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
            await stream_hub.shutdown()
            watcher.close()
            video_mgr.shutdown()
            await codex_bridge.aclose()
            await bridge.aclose()
            events.flush()
            events.cleanup_sentinels()
            auth.save_if_dirty()
            store.close(checkpoint=True)

    app = FastAPI(
        title="Antigravity Mobile Bridge",
        version="2.0.0",
        lifespan=lifespan,
        default_response_class=FastJSONResponse,
    )
    app.state.settings = cfg
    app.state.auth = auth
    app.state.store = store
    app.state.bridge = bridge
    app.state.codex_store = codex_store
    app.state.codex_bridge = codex_bridge
    app.state.events = events
    app.state.skills = skills_registry
    app.state.push = push_mgr
    app.state.faceid = faceid_mgr
    app.state.preview_tickets = preview_tickets
    app.state.video_mgr = video_mgr
    app.state.subagent_tracker = subagent_tracker
    app.state.watcher = watcher
    app.state.stream_hub = stream_hub

    app.add_middleware(NonSSEGZipMiddleware, minimum_size=500, compresslevel=5)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    async def require_auth(raw_token: Optional[str] = Depends(extract_token)) -> dict[str, Any]:
        # Runs directly on the event loop (~3us HMAC lookup, zero anyio threadpool hop)
        device = auth.verify_token(raw_token, defer_save=True)
        if not device:
            raise HTTPException(status_code=401, detail="未授权访问，请先完成设备配对")
        if auth._dirty:
            asyncio.create_task(asyncio.to_thread(auth.save_if_dirty))
        return device

    idempotency_ttl_sec = 120.0
    idempotency_max_entries = 512
    idempotency_completed: dict[str, tuple[float, dict[str, Any]]] = {}
    idempotency_inflight: dict[str, asyncio.Future[tuple[str, Any]]] = {}

    async def run_idempotent(
        scope: str,
        request: Request,
        device: dict[str, Any],
        body_client_id: Optional[str],
        action: Callable[[], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        raw_key = (request.headers.get("Idempotency-Key") or body_client_id or "").strip()[:160]
        if not raw_key:
            return await action()

        dev_id = str(device.get("device_id") or device.get("id") or "default")
        full_key = f"{scope}:{dev_id}:{raw_key}"
        now = time.monotonic()

        expired = [k for k, (ts, _) in idempotency_completed.items() if now - ts > idempotency_ttl_sec]
        for k in expired:
            idempotency_completed.pop(k, None)

        cached = idempotency_completed.get(full_key)
        if cached is not None:
            return {**cached[1], "deduplicated": True}

        inflight = idempotency_inflight.get(full_key)
        if inflight is not None:
            status, payload = await asyncio.shield(inflight)
            if status == "ok":
                return {**payload, "deduplicated": True}
            raise payload

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[tuple[str, Any]] = loop.create_future()
        idempotency_inflight[full_key] = fut
        try:
            result = await action()
        except Exception as exc:
            if not fut.done():
                fut.set_result(("err", exc))
            raise
        except BaseException:
            if not fut.done():
                fut.set_result(("err", RuntimeError("request cancelled")))
            raise
        else:
            while len(idempotency_completed) >= idempotency_max_entries:
                oldest_key = min(idempotency_completed, key=lambda k: idempotency_completed[k][0])
                idempotency_completed.pop(oldest_key, None)
            idempotency_completed[full_key] = (time.monotonic(), dict(result))
            if not fut.done():
                fut.set_result(("ok", result))
            return result
        finally:
            if idempotency_inflight.get(full_key) is fut:
                idempotency_inflight.pop(full_key, None)

    # ---------- Public & Localhost-Only System Endpoints ----------

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "antigravity-mobile-bridge",
            "version": "2.0.0",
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
            is_sub, conv, _sub_meta = await _is_subagent_conversation(cid)
            if is_sub:
                await asyncio.to_thread(subagent_tracker.mark_stopped, cid)
                return {"ok": True, "skipped": "subagent"}
            await asyncio.to_thread(store.sync_transcripts, cid)
            if body.fully_idle:
                events.clear_stop(cid)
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
            # Reuse O(1) incremental tail cache instead of re-reading full transcript
            latest_reply_text = await asyncio.to_thread(store.get_latest_assistant_reply, cid)
            if latest_reply_text:
                snippet = " ".join(latest_reply_text.split())[:160]
                first_vid = extract_first_video_path_from_text(latest_reply_text)
                if first_vid:
                    asyncio.create_task(_maybe_prewarm_video_path(first_vid, cid))
            stream_hub.notify_transcript_hint(cid)
            _wake_event(bg_sync_event)

        if body.error:
            snippet = f"执行异常：{body.error[:120]}"

        now_ts = time.time()
        reply_ts = now_ts
        if cid:
            tr_path = cfg.brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                tr_mtime = tr_path.stat().st_mtime
                if (now_ts - 15.0) <= tr_mtime <= now_ts:
                    reply_ts = tr_mtime
            except OSError:
                pass
            if not body.error:
                view_ts, archived, archival_ts = await asyncio.to_thread(
                    _read_desktop_annotation_state, annotations_dir, cid, desktop_view_cache
                )
                if (view_ts is not None and view_ts >= reply_ts) or (
                    archived and (archival_ts is None or archival_ts >= reply_ts)
                ):
                    return {"ok": True, "skipped": "desktop_already_read"}

        note = events.push_notification(
            conversation_id=cid,
            title=title,
            project_name=project_name,
            snippet=snippet or "任务已完成，点击查看详情",
            termination_reason=body.termination_reason,
            kind="task_error" if body.error else "task_done",
            created_at_ts=reply_ts,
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

        is_sub, _, sub_meta = await _is_subagent_conversation(cid)
        if is_sub:
            parent_id = str(sub_meta.get("parent_id") or "").strip()
            if parent_id:
                await asyncio.to_thread(
                    subagent_tracker.mark_running,
                    parent_id=parent_id,
                    child_id=cid,
                    title=str(sub_meta.get("title") or ""),
                    started_at=str(sub_meta.get("started_at") or ""),
                )
            return {"ok": True, "skipped": "subagent", "marked_read": 0}

        marked = events.mark_conversation_read(cid)
        # Preserve stop brake during the 4s window of our own stop signal's PreInvocation wake
        events.clear_stop(cid, min_age_seconds=4.0)
        await asyncio.to_thread(
            store.set_run_state, cid, "RUN_STATE_RUNNING", touch_updated=True
        )
        events.broadcast_conversation_state(cid, "RUN_STATE_RUNNING")
        return {"ok": True, "conversation_id": cid, "marked_read": marked}

    @app.get("/api/hooks/stop-status/{conversation_id}")
    async def hook_stop_status(conversation_id: str, request: Request) -> dict[str, Any]:
        """Localhost-only ultra-fast (<1ms) PreToolUse stop-brake status check."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机 Hook 调用")
        return {
            "conversation_id": conversation_id,
            "stop_requested": events.is_stop_requested(conversation_id),
        }

    @app.post("/api/hooks/pre-tool")
    async def hook_pre_tool_approval(body: HookPreToolRequest, request: Request) -> dict[str, Any]:
        """Localhost-only PreToolUse Hook gate: asks connected phone for Allow/Deny on risky tools."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅限本机 Hook 调用")

        cid = body.conversation_id.strip()
        if cid and events.is_stop_requested(cid):
            return {
                "decision": "deny",
                "mode": "mobile_stopped",
                "reason": "用户已从手机端点击停止，请立即中止当前任务的一切后续工具调用与修改。",
            }
        title = "Antigravity 会话"
        project_name = ""
        if cid:
            _, conv, _ = await _is_subagent_conversation(cid)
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

    @app.post("/api/hooks/ask-question")
    async def hook_ask_question(
        body: HookAskQuestionRequest, request: Request
    ) -> dict[str, Any]:
        """Localhost-only PreToolUse hook endpoint for interactive mobile `ask_question` prompts."""
        if not is_localhost_request(request):
            raise HTTPException(status_code=403, detail="仅允许本机 Hook 调用")

        cid = body.conversation_id.strip()
        if cid and events.is_stop_requested(cid):
            return {
                "answered": False,
                "mode": "mobile_stopped",
                "decision": "deny",
                "reason": "用户已从手机端点击停止，请立即中止当前任务。",
            }

        norm_qs: list[dict[str, Any]] = []
        for idx, raw_q in enumerate(body.questions or []):
            if not isinstance(raw_q, dict):
                continue
            q_text = str(raw_q.get("question") or "").strip()
            if not q_text:
                continue
            opts: list[dict[str, str]] = []
            for raw_opt in (raw_q.get("options") or []):
                if isinstance(raw_opt, str) and raw_opt.strip():
                    opts.append({"label": raw_opt.strip(), "description": ""})
                elif isinstance(raw_opt, dict) and raw_opt.get("label"):
                    opts.append(
                        {
                            "label": str(raw_opt["label"]).strip(),
                            "description": str(raw_opt.get("description") or "").strip(),
                        }
                    )
            norm_qs.append(
                {
                    "id": str(raw_q.get("id") or f"q{idx + 1}"),
                    "header": str(raw_q.get("header") or "").strip(),
                    "question": q_text,
                    "options": opts,
                    "is_multi_select": bool(raw_q.get("is_multi_select")),
                    "allow_other": True,
                }
            )
        if not norm_qs:
            return {"answered": False, "mode": "empty", "decision": "allow"}

        title = "Antigravity 会话"
        project_name = ""
        if cid:
            _, conv, _ = await _is_subagent_conversation(cid)
            if conv:
                title = conv.get("title") or title
                project_name = conv.get("project_name") or ""
        if not project_name and body.workspace_name.strip():
            project_name = body.workspace_name.strip()

        if events.active_subscriber_count > 0 and push_mgr.subscription_count() > 0:
            asyncio.create_task(
                asyncio.to_thread(
                    push_mgr.send_push,
                    title=f"❓ 需要您选择 · {project_name or title}",
                    body=norm_qs[0]["question"][:120],
                    url=f"/?cid={cid}" if cid else "/",
                    tag=f"agy-q-{cid or 'global'}",
                    conversation_id=cid,
                    kind="approval",
                )
            )

        res = await events.request_question(
            conversation_id=cid,
            conversation_title=title,
            project_name=project_name,
            questions=norm_qs,
            timeout_seconds=body.timeout_seconds,
            require_mobile_online=body.require_mobile_online,
            engine="antigravity",
        )
        if not res.get("answered"):
            return {"answered": False, "mode": res.get("mode", "timeout"), "decision": "allow"}

        ans_map = res.get("answers") or {}
        lines: list[str] = []
        for idx, q in enumerate(norm_qs, start=1):
            vals = ans_map.get(q["id"]) or []
            joined = "；".join(str(v).strip() for v in vals if str(v).strip())
            if joined:
                lines.append(f"A{idx}（{q['question']}）: {joined}")
        formatted = "\n".join(lines) if lines else "用户已确认默认推荐选项"
        return {
            "answered": True,
            "mode": "mobile_answered",
            "decision": "deny",
            "reason": (
                "用户已在手机端完成选择，请直接按以下用户的最终决定继续执行，无需再次调用 ask_question：\n"
                + formatted
            ),
            "formatted_answer": formatted,
        }

    # ---------- Global Events, Floating Bubble Notifications & Remote Approvals ----------

    @app.get("/api/events/pending")
    async def get_pending_events(_device: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
        await _reconcile_desktop_read_notifications()
        unread = events.list_notifications(only_unread=True)[:20]
        return {
            "notifications": unread,
            "unread_count": len(unread),
            "approvals": events.list_pending_approvals(),
            "questions": events.list_pending_questions(),
            "online_clients": events.active_subscriber_count,
        }

    @app.get("/api/events/stream")
    async def stream_global_events(
        request: Request,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> StreamingResponse:
        """Global SSE channel for unread notifications & real-time remote approval/question cards."""
        await _reconcile_desktop_read_notifications()
        q = events.subscribe()

        async def event_gen():
            try:
                init_payload = {
                    "notifications": events.list_notifications(only_unread=True)[:20],
                    "approvals": events.list_pending_approvals(),
                    "questions": events.list_pending_questions(),
                }
                yield f"event: init\ndata: {dumps_str(init_payload)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=8.0)
                        if msg is None:
                            break
                        yield f"event: {msg['event']}\ndata: {dumps_str(msg['data'])}\n\n"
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

    @app.post("/api/questions/{question_id}/answer")
    async def answer_question(
        question_id: str,
        body: QuestionAnswerRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        ok = events.resolve_question(
            question_id,
            body.answers,
            cancelled=body.cancelled,
            reason=body.reason,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="该选择弹窗已超时或已被处理")
        return {"ok": True, "question_id": question_id, "cancelled": body.cancelled}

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
        lan_ip = await asyncio.to_thread(detect_lan_ipv4)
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
        ls_status, codex_status, lan_ip, counts, codex_counts = await asyncio.gather(
            bridge.check_ls_status(),
            codex_bridge.check_status(),
            asyncio.to_thread(detect_lan_ipv4),
            asyncio.to_thread(store.get_counts),
            asyncio.to_thread(codex_store.get_counts),
        )
        available_engines = ["antigravity"]
        if codex_status.get("available"):
            available_engines.append("codex")
        return {
            "hostname": cfg.local_hostname,
            "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
            "lan_ip": lan_ip or "",
            "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
            "desktop_bridge": ls_status,
            "codex_bridge": {**codex_status, "counts": codex_counts},
            "available_engines": available_engines,
            "counts": counts,
        }

    @app.get("/api/bootstrap")
    async def get_home_bootstrap(
        request: Request,
        engine: str = Query(default="antigravity"),
        limit: int = Query(default=100, ge=1, le=200),
        per_project: int = Query(default=3, ge=1, le=20),
        q: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        """Unified slim HomeView bootstrap (~9.3x smaller cold, 0 B on ETag 304 hit)."""
        eng = _normalize_engine(engine)
        if refresh:
            if eng == "codex":
                codex_store.bump_revision()
            else:
                await quick_sync(force=True)
                await _reconcile_desktop_read_notifications()
        ls_status, codex_status, lan_ip, codex_counts = await asyncio.gather(
            bridge.check_ls_status(),
            codex_bridge.check_status(),
            asyncio.to_thread(detect_lan_ipv4),
            asyncio.to_thread(codex_store.get_counts),
        )
        available_engines = ["antigravity"]
        if codex_status.get("available"):
            available_engines.append("codex")
        codex_block = {**codex_status, "counts": codex_counts}
        status_sig = (
            eng,
            bool(ls_status.get("ls_configured")),
            str(ls_status.get("ls_address") or ""),
            bool(ls_status.get("ls_reachable")),
            bool(ls_status.get("agentapi_available")),
            str(ls_status.get("error") or ""),
            bool(codex_status.get("available")),
            bool(codex_status.get("app_server_running")),
            str(codex_status.get("default_model") or ""),
            str(lan_ip or ""),
        )
        if eng == "codex":
            rev = codex_store.revision
            if q:
                data = await asyncio.to_thread(
                    codex_store.get_bootstrap_data, limit=limit, per_project=per_project, query=q
                )
                data["system_status"] = {
                    "hostname": cfg.local_hostname,
                    "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
                    "lan_ip": lan_ip or "",
                    "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
                    "desktop_bridge": ls_status,
                    "codex_bridge": codex_block,
                    "available_engines": available_engines,
                    "counts": data["counts"],
                }
                return FastJSONResponse(content=data)
            return await asyncio.to_thread(
                snapshot_cache.get_or_build,
                ("bootstrap", "codex", limit, per_project, status_sig),
                rev,
                request,
                lambda: {
                    **(
                        boot := codex_store.get_bootstrap_data(
                            limit=limit, per_project=per_project, query=None
                        )
                    ),
                    "system_status": {
                        "hostname": cfg.local_hostname,
                        "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
                        "lan_ip": lan_ip or "",
                        "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
                        "desktop_bridge": ls_status,
                        "codex_bridge": codex_block,
                        "available_engines": available_engines,
                        "counts": boot["counts"],
                    },
                },
            )

        rev = store.revision
        if q:
            data = await asyncio.to_thread(
                store.get_bootstrap_data, limit=limit, per_project=per_project, query=q
            )
            data["engine"] = "antigravity"
            data["system_status"] = {
                "hostname": cfg.local_hostname,
                "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
                "lan_ip": lan_ip or "",
                "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
                "desktop_bridge": ls_status,
                "codex_bridge": codex_block,
                "available_engines": available_engines,
                "counts": data["counts"],
            }
            return FastJSONResponse(content=data)
        return await asyncio.to_thread(
            snapshot_cache.get_or_build,
            ("bootstrap", "antigravity", limit, per_project, status_sig),
            rev,
            request,
            lambda: {
                "engine": "antigravity",
                **(
                    boot := store.get_bootstrap_data(
                        limit=limit, per_project=per_project, query=None
                    )
                ),
                "system_status": {
                    "hostname": cfg.local_hostname,
                    "bonjour_url": f"http://{cfg.bonjour_host}:{cfg.port}",
                    "lan_ip": lan_ip or "",
                    "lan_url": f"http://{lan_ip}:{cfg.port}" if lan_ip else "",
                    "desktop_bridge": ls_status,
                    "codex_bridge": codex_block,
                    "available_engines": available_engines,
                    "counts": boot["counts"],
                },
            },
        )

    @app.post("/api/system/sync")
    async def trigger_sync(
        engine: str = Query(default="antigravity"),
        deep: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        if _normalize_engine(engine) == "codex":
            codex_store.bump_revision()
            counts = await asyncio.to_thread(codex_store.get_counts)
            return {"ok": True, "engine": "codex", "counts": counts}
        if deep:
            return await deep_sync(max_pages=20)
        return await quick_sync(force=True)

    @app.get("/api/projects")
    async def list_projects(
        request: Request,
        engine: str = Query(default="antigravity"),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        eng = _normalize_engine(engine)
        if eng == "codex":
            return await asyncio.to_thread(
                snapshot_cache.get_or_build,
                ("projects", "codex"),
                codex_store.revision,
                request,
                lambda: {"projects": codex_store.list_projects()},
            )
        return await asyncio.to_thread(
            snapshot_cache.get_or_build,
            ("projects", "antigravity"),
            store.revision,
            request,
            lambda: {"projects": store.list_projects()},
        )

    @app.get("/api/projects/grouped")
    async def list_projects_grouped(
        request: Request,
        engine: str = Query(default="antigravity"),
        per_project: int = Query(default=3, ge=1, le=20),
        q: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
        slim: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        """Return vertical project groups with latest N conversations each."""
        eng = _normalize_engine(engine)
        if eng == "codex":
            if refresh:
                codex_store.bump_revision()
            if q:
                groups = await asyncio.to_thread(
                    codex_store.list_grouped_by_project,
                    per_project=per_project,
                    query=q,
                    slim=slim,
                )
                return FastJSONResponse(content={"groups": groups, "project_count": len(groups)})
            return await asyncio.to_thread(
                snapshot_cache.get_or_build,
                ("grouped", "codex", per_project, slim),
                codex_store.revision,
                request,
                lambda: (
                    lambda gs: {"groups": gs, "project_count": len(gs)}
                )(codex_store.list_grouped_by_project(per_project=per_project, slim=slim)),
            )
        if refresh:
            await quick_sync(force=True)
            await _reconcile_desktop_read_notifications()
        if q:
            groups = await asyncio.to_thread(
                store.list_grouped_by_project,
                per_project=per_project,
                query=q,
                slim=slim,
            )
            return FastJSONResponse(content={"groups": groups, "project_count": len(groups)})
        return await asyncio.to_thread(
            snapshot_cache.get_or_build,
            ("grouped", "antigravity", per_project, slim),
            store.revision,
            request,
            lambda: (
                lambda gs: {"groups": gs, "project_count": len(gs)}
            )(store.list_grouped_by_project(per_project=per_project, slim=slim)),
        )

    @app.get("/api/models")
    async def list_models(
        engine: str = Query(default="antigravity"),
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        eng = _normalize_engine(engine)
        if eng == "codex":
            models = await codex_bridge.list_models(force_refresh=refresh)
            return {"models": models, "engine": "codex"}
        models = await bridge.list_models(force_refresh=refresh)
        return {"models": models, "engine": "antigravity"}

    @app.get("/api/skills")
    async def list_skills(
        engine: str = Query(default="antigravity"),
        project_id: Optional[str] = Query(default=None),
        conversation_id: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """List desktop Antigravity or Codex skills (project workspace + user global + plugins)."""
        eng = _normalize_engine(engine)
        if conversation_id and engine == "antigravity":
            eng = await _resolve_conversation_engine(conversation_id)
        target_pid = (project_id or "").strip()
        project_folder = ""
        if eng == "codex":
            if conversation_id:
                conv = await asyncio.to_thread(codex_store.get_conversation, conversation_id)
                if conv:
                    project_folder = str(conv.get("cwd") or "")
                    if not target_pid:
                        target_pid = str(conv.get("project_id") or "")
            if not project_folder and target_pid:
                proj = await asyncio.to_thread(codex_store.get_project, target_pid)
                if proj:
                    project_folder = str(proj.get("primary_folder") or "")
            items = await asyncio.to_thread(
                codex_store.list_skills,
                project_folder=project_folder,
                force_refresh=refresh,
            )
            return {"skills": items, "count": len(items), "project_folder": project_folder, "engine": "codex"}

        if not target_pid and conversation_id:
            conv = await asyncio.to_thread(store.get_conversation, conversation_id)
            if conv:
                target_pid = str(conv.get("project_id") or "")
        if target_pid:
            proj = await asyncio.to_thread(store.get_project, target_pid)
            if proj:
                project_folder = str(proj.get("primary_folder") or "")
        items = await asyncio.to_thread(
            skills_registry.list_skills,
            project_folder=project_folder,
            force_refresh=refresh,
        )
        return {"skills": items, "count": len(items), "project_folder": project_folder, "engine": "antigravity"}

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
        request: Request,
        engine: str = Query(default="antigravity"),
        project_id: Optional[str] = Query(default=None),
        q: Optional[str] = Query(default=None),
        run_state: Optional[str] = Query(default=None),
        include_archived: bool = Query(default=False),
        refresh: bool = Query(default=False),
        slim: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        eng = _normalize_engine(engine)
        if eng == "codex":
            if refresh:
                codex_store.bump_revision()
            if q:
                items = await asyncio.to_thread(
                    codex_store.list_conversations,
                    project_id=project_id,
                    query=q,
                    run_state=run_state,
                    include_archived=include_archived,
                    slim=slim,
                    limit=limit,
                    offset=offset,
                )
                return FastJSONResponse(content={"conversations": items, "count": len(items)})
            return await asyncio.to_thread(
                snapshot_cache.get_or_build,
                ("convs", "codex", project_id or "", run_state or "", include_archived, slim, limit, offset),
                codex_store.revision,
                request,
                lambda: (
                    lambda its: {"conversations": its, "count": len(its)}
                )(
                    codex_store.list_conversations(
                        project_id=project_id,
                        run_state=run_state,
                        include_archived=include_archived,
                        slim=slim,
                        limit=limit,
                        offset=offset,
                    )
                ),
            )
        if refresh:
            await quick_sync(force=True)
            await _reconcile_desktop_read_notifications()
        if q:
            items = await asyncio.to_thread(
                store.list_conversations,
                project_id=project_id,
                query=q,
                run_state=run_state,
                include_archived=include_archived,
                slim=slim,
                limit=limit,
                offset=offset,
            )
            return FastJSONResponse(content={"conversations": items, "count": len(items)})
        return await asyncio.to_thread(
            snapshot_cache.get_or_build,
            ("convs", "antigravity", project_id or "", run_state or "", include_archived, slim, limit, offset),
            store.revision,
            request,
            lambda: (
                lambda its: {"conversations": its, "count": len(its)}
            )(
                store.list_conversations(
                    project_id=project_id,
                    run_state=run_state,
                    include_archived=include_archived,
                    slim=slim,
                    limit=limit,
                    offset=offset,
                )
            ),
        )

    @app.post("/api/conversations")
    async def create_conversation(
        body: CreateConversationRequest,
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        eng = _normalize_engine(body.engine)

        async def _do_create() -> dict[str, Any]:
            attachments: list[dict[str, Any]] = []
            for aid in body.attachment_ids:
                rec = await asyncio.to_thread(store.get_attachment_record, aid)
                if rec:
                    attachments.append(rec)

            if eng == "codex":
                target_cwd = (body.cwd or "").strip()
                if not target_cwd and body.project_id:
                    proj = await asyncio.to_thread(codex_store.get_project, body.project_id)
                    if proj and proj.get("primary_folder"):
                        target_cwd = str(proj["primary_folder"])
                try:
                    conv_obj = await codex_bridge.create_conversation(
                        prompt_text=body.prompt,
                        cwd=target_cwd or None,
                        title=body.title,
                        model=body.model,
                        reasoning_effort=body.reasoning_effort,
                        approval_policy=body.approval_policy,
                        attachments=attachments,
                    )
                except CodexBridgeError as exc:
                    raise HTTPException(status_code=502, detail=str(exc))
                return {
                    "conversation": conv_obj,
                    "raw": conv_obj,
                    "attached_count": len(attachments),
                }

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

        return await run_idempotent(
            f"create_conv:{eng}",
            request,
            device,
            body.client_id,
            _do_create,
        )

    @app.get("/api/conversations/{conversation_id}")
    async def get_conversation(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        if await _resolve_conversation_engine(conversation_id) == "codex":
            conv = await asyncio.to_thread(codex_store.get_conversation, conversation_id)
            if not conv:
                raise HTTPException(status_code=404, detail="未找到该会话")
            return {"conversation": conv}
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
        if await _resolve_conversation_engine(conversation_id) == "codex":
            try:
                updated = await codex_bridge.update_conversation(conversation_id, annotations)
            except CodexBridgeError as exc:
                raise HTTPException(status_code=502, detail=str(exc))
            if annotations.get("archived"):
                events.mark_conversation_read(conversation_id)
            return {"conversation": updated}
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
        before_step: Optional[int] = Query(default=None),
        limit: int = Query(default=200, ge=1, le=1000),
        include_full: bool = Query(default=False),
        slim: bool = Query(default=False),
        include_thinking: bool = Query(default=True),
        mark_read: bool = Query(default=True),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """O(delta) incremental step sync powered by TranscriptTailEngine or CodexStoreReader."""
        if mark_read:
            events.mark_conversation_read(conversation_id)
        if await _resolve_conversation_engine(conversation_id) == "codex":
            payload = await asyncio.to_thread(
                codex_store.get_steps,
                conversation_id,
                after_step=after_step,
                before_step=before_step,
                limit=limit,
                include_full=include_full,
                slim=slim,
                include_thinking=include_thinking,
            )
            payload["active_subagents"] = await asyncio.to_thread(
                codex_store.get_active_subagents, conversation_id
            )
            return payload

        payload = await asyncio.to_thread(
            store.get_steps,
            conversation_id,
            after_step=after_step,
            before_step=before_step,
            limit=limit,
            include_full=include_full,
            slim=slim,
            include_thinking=include_thinking,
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
                if live_state == "RUN_STATE_RUNNING" and events.is_stop_requested(conversation_id):
                    live_state = "RUN_STATE_CANCELLING"
                elif live_state == "RUN_STATE_IDLE" and events.is_stop_requested(conversation_id):
                    events.clear_stop(conversation_id, min_age_seconds=2.0)
                run_state = live_state
                await asyncio.to_thread(store.set_run_state, conversation_id, run_state)
        except Exception:
            pass
        if run_state == "RUN_STATE_RUNNING" and events.is_stop_requested(conversation_id):
            run_state = "RUN_STATE_CANCELLING"
        payload["run_state"] = run_state
        payload["active_subagents"] = await _collect_active_subagents(
            conversation_id, discover_from_transcript=True
        )
        return payload

    @app.get("/api/conversations/{conversation_id}/steps/{step_index}/thinking")
    async def get_conversation_step_thinking(
        conversation_id: str,
        step_index: int,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """On-demand O(1) thinking text fetch for slim-mode lazy trace disclosure."""
        if await _resolve_conversation_engine(conversation_id) == "codex":
            thinking = await asyncio.to_thread(
                codex_store.get_step_thinking, conversation_id, step_index
            )
        else:
            thinking = await asyncio.to_thread(
                store.get_step_thinking, conversation_id, step_index
            )
        if thinking is None:
            raise HTTPException(status_code=404, detail="未找到指定步骤")
        return {
            "conversation_id": conversation_id,
            "step_index": step_index,
            "thinking": thinking,
        }

    @app.get("/api/conversations/{conversation_id}/stream")
    async def stream_conversation_steps(
        conversation_id: str,
        request: Request,
        after_step: int = Query(default=-1),
        slim: bool = Query(default=False),
        include_thinking: bool = Query(default=True),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> StreamingResponse:
        """Shared kqueue-driven SSE stream fanning out single-parse transcript updates to N clients."""
        sub, unsubscribe = stream_hub.subscribe(
            conversation_id,
            after_step=after_step,
            slim=slim,
            include_thinking=include_thinking,
        )

        async def event_gen():
            try:
                # Flush an immediate initial ping so mobile EventSource.onopen resolves in 1 RTT
                yield "event: ping\ndata: {}\n\n"
                while True:
                    if sub.closed or await request.is_disconnected():
                        break
                    try:
                        # Strict wall-clock 8s heartbeat for mobile Wi-Fi <-> 5G watchdog
                        frame = await asyncio.wait_for(sub.queue.get(), timeout=8.0)
                        if frame is None:
                            break
                        yield frame
                    except asyncio.TimeoutError:
                        if sub.closed:
                            break
                        yield "event: ping\ndata: {}\n\n"
            finally:
                unsubscribe()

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
        request: Request,
        device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Send a follow-up message (with optional uploaded attachments) to a desktop conversation."""
        async def _do_send() -> dict[str, Any]:
            events.clear_stop(conversation_id)
            attachments: list[dict[str, Any]] = []
            for aid in body.attachment_ids:
                rec = await asyncio.to_thread(store.get_attachment_record, aid)
                if rec:
                    attachments.append(rec)

            if await _resolve_conversation_engine(conversation_id) == "codex":
                if not (body.content or "").strip() and not attachments:
                    raise HTTPException(status_code=400, detail="消息内容与附件不能同时为空")
                try:
                    res = await codex_bridge.send_message(
                        conversation_id,
                        prompt_text=body.content,
                        attachments=attachments,
                        model=body.model,
                        reasoning_effort=body.reasoning_effort,
                        approval_policy=body.approval_policy,
                    )
                except CodexBridgeError as exc:
                    raise HTTPException(status_code=502, detail=str(exc))
                return {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "attached_count": len(attachments),
                    "bridge_result": res,
                }

            final_prompt = build_prompt_with_attachments(body.content, attachments)
            if not final_prompt:
                raise HTTPException(status_code=400, detail="消息内容与附件不能同时为空")

            try:
                res = await bridge.send_message(
                    conversation_id, final_prompt, title=body.title, model=body.model
                )
            except DesktopBridgeError as exc:
                raise HTTPException(status_code=502, detail=str(exc))
            return {
                "ok": True,
                "conversation_id": conversation_id,
                "attached_count": len(attachments),
                "bridge_result": res,
            }

        return await run_idempotent(
            f"send_msg:{conversation_id}",
            request,
            device,
            body.client_id,
            _do_send,
        )

    @app.post("/api/conversations/{conversation_id}/stop")
    async def stop_conversation(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Stop an active conversation (Antigravity dual-brake or Codex turn/interrupt)."""
        events.request_stop(conversation_id)
        if await _resolve_conversation_engine(conversation_id) == "codex":
            events.broadcast_conversation_state(conversation_id, "RUN_STATE_CANCELLING")
            res = await codex_bridge.send_stop_signal(conversation_id)
            return {
                "ok": bool(res.get("ok", True)),
                "conversation_id": conversation_id,
                "stop_requested": True,
                "signal_sent": bool(res.get("interrupted", False)),
                "signal_error": str(res.get("error") or ""),
            }
        await asyncio.to_thread(
            store.set_run_state, conversation_id, "RUN_STATE_CANCELLING", touch_updated=False
        )
        events.broadcast_conversation_state(conversation_id, "RUN_STATE_CANCELLING")
        signal_sent = False
        signal_error = ""
        try:
            await bridge.send_stop_signal(conversation_id)
            signal_sent = True
        except DesktopBridgeError as exc:
            signal_error = str(exc)
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "stop_requested": True,
            "signal_sent": signal_sent,
            "signal_error": signal_error,
        }

    @app.post("/api/conversations/{conversation_id}/compact")
    async def compact_conversation(
        conversation_id: str,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Request context compaction inside an active desktop conversation."""
        if await _resolve_conversation_engine(conversation_id) == "codex":
            try:
                res = await codex_bridge.compact_conversation(conversation_id)
            except CodexBridgeError as exc:
                raise HTTPException(status_code=502, detail=str(exc))
            return {"ok": True, "conversation_id": conversation_id, "bridge_result": res}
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
        if await _resolve_conversation_engine(conversation_id) == "codex":
            steps_data = await asyncio.to_thread(
                codex_store.get_steps, conversation_id, after_step=-1, limit=1
            )
            conv = await asyncio.to_thread(codex_store.get_conversation, conversation_id)
            git_info: dict[str, Any] = {"is_git": False, "status": [], "diff": ""}
            folder = str((conv or {}).get("cwd") or "")
            if not folder and conv and conv.get("project_id"):
                proj = await asyncio.to_thread(codex_store.get_project, conv["project_id"])
                if proj and proj.get("primary_folder"):
                    folder = str(proj["primary_folder"])
            if folder:
                git_info = await bridge.get_git_diff_summary(folder)
            return {
                "conversation_id": conversation_id,
                "modified_files": steps_data.get("modified_files") or [],
                "git": git_info,
            }
        steps_data = await asyncio.to_thread(store.get_steps, conversation_id, after_step=-1, limit=1)
        conv = await asyncio.to_thread(store.get_conversation, conversation_id)
        git_info = {"is_git": False, "status": [], "diff": ""}
        if conv and conv.get("project_id"):
            proj = await asyncio.to_thread(store.get_project, conv["project_id"])
            if proj and proj.get("primary_folder"):
                git_info = await bridge.get_git_diff_summary(proj["primary_folder"])
        return {
            "conversation_id": conversation_id,
            "modified_files": steps_data["modified_files"],
            "git": git_info,
        }

    async def _collect_conversation_access(
        conversation_id: str = "",
        project_id: str = "",
        *,
        include_transcript_refs: bool = False,
    ) -> tuple[list[str], list[str]]:
        """Collect whitelisted project folders and explicit file paths for a conversation."""
        folders: list[str] = []
        exact_paths: list[str] = []

        target_pid = (project_id or "").strip()
        cid = (conversation_id or "").strip()
        is_codex = bool(cid and await _resolve_conversation_engine(cid) == "codex")
        if cid:
            if is_codex:
                conv = await asyncio.to_thread(codex_store.get_conversation, cid)
                if conv:
                    if not target_pid:
                        target_pid = str(conv.get("project_id") or "")
                    if conv.get("cwd"):
                        folders.append(str(conv["cwd"]))
                if include_transcript_refs:
                    try:
                        exact_paths.extend(
                            await asyncio.to_thread(codex_store.get_referenced_paths, cid)
                        )
                    except Exception:
                        pass
            else:
                conv = await asyncio.to_thread(store.get_conversation, cid)
                if conv:
                    if not target_pid:
                        target_pid = str(conv.get("project_id") or "")
                    for mf in conv.get("modified_files") or []:
                        if isinstance(mf, dict) and mf.get("path"):
                            exact_paths.append(str(mf["path"]))
                if include_transcript_refs:
                    try:
                        # O(1) incremental cached references across compact & full logs
                        exact_paths.extend(
                            await asyncio.to_thread(store.get_referenced_paths, cid)
                        )
                    except Exception:
                        pass

        if target_pid:
            proj = (
                await asyncio.to_thread(codex_store.get_project, target_pid)
                if is_codex
                else await asyncio.to_thread(store.get_project, target_pid)
            )
            if not proj and not is_codex:
                try:
                    await asyncio.to_thread(store.sync_projects)
                    proj = await asyncio.to_thread(store.get_project, target_pid)
                except Exception:
                    pass
            if not proj:
                proj = await asyncio.to_thread(codex_store.get_project, target_pid)
            if proj:
                if proj.get("primary_folder"):
                    folders.append(str(proj["primary_folder"]))
                for fld in proj.get("folders") or []:
                    if fld:
                        folders.append(str(fld))
        return folders, exact_paths

    async def _authorize_conversation_file(
        raw_path: str,
        conversation_id: str = "",
        project_id: str = "",
        *,
        allow_rules_skills_md: bool = True,
    ) -> Path:
        """<1ms fast-path authorization against project/inbox/modified_files;
        only scans transcript.jsonl lazily on 403 for cross-directory cited links."""
        folders, exact_paths = await _collect_conversation_access(
            conversation_id, project_id, include_transcript_refs=False
        )
        try:
            return await asyncio.to_thread(
                resolve_authorized_path,
                raw_path,
                settings=cfg,
                conversation_id=conversation_id,
                project_folders=folders,
                allowed_exact_paths=exact_paths,
                allow_rules_skills_md=allow_rules_skills_md,
                allow_mobile_inbox=True,
            )
        except HTTPException as exc:
            if exc.status_code == 403 and (conversation_id or "").strip():
                folders_full, exact_full = await _collect_conversation_access(
                    conversation_id, project_id, include_transcript_refs=True
                )
                return await asyncio.to_thread(
                    resolve_authorized_path,
                    raw_path,
                    settings=cfg,
                    conversation_id=conversation_id,
                    project_folders=folders_full,
                    allowed_exact_paths=exact_full,
                    allow_rules_skills_md=allow_rules_skills_md,
                    allow_mobile_inbox=True,
                )
            raise

    async def _maybe_prewarm_video_path(raw_path: str, conversation_id: str) -> None:
        try:
            resolved = await _authorize_conversation_file(
                raw_path, conversation_id, "", allow_rules_skills_md=False
            )
            if classify_file_kind(resolved) == "video":
                await asyncio.to_thread(ensure_video_thumbnail, resolved, cfg.thumbs_dir)
                await asyncio.to_thread(video_mgr.prewarm_hls_background, resolved)
        except Exception:
            pass

    @app.get("/api/files/content")
    async def get_document_content(
        path: str = Query(...),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Read a whitelisted local Markdown/text document for mobile preview & one-tap copy."""
        folders, exact_paths = await _collect_conversation_access(
            conversation_id, project_id, include_transcript_refs=False
        )
        try:
            return await asyncio.to_thread(
                read_safe_document,
                path,
                settings=cfg,
                conversation_id=conversation_id,
                project_folders=folders,
                allowed_exact_paths=exact_paths,
            )
        except HTTPException as exc:
            if exc.status_code == 403 and conversation_id.strip():
                folders_full, exact_full = await _collect_conversation_access(
                    conversation_id, project_id, include_transcript_refs=True
                )
                return await asyncio.to_thread(
                    read_safe_document,
                    path,
                    settings=cfg,
                    conversation_id=conversation_id,
                    project_folders=folders_full,
                    allowed_exact_paths=exact_full,
                )
            raise

    @app.get("/api/files/info")
    async def get_file_info(
        path: str = Query(...),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Inspect whitelisted file metadata (type, size, PDF page count & render availability)."""
        resolved = await _authorize_conversation_file(
            path, conversation_id, project_id, allow_rules_skills_md=True
        )
        return await asyncio.to_thread(build_file_info, resolved)

    @app.api_route("/api/files/raw", methods=["GET", "HEAD"])
    async def get_file_raw(
        request: Request,
        path: str = Query(...),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        thumb: bool = Query(default=False),
        download: bool = Query(default=False),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        """Stream any whitelisted image/video/audio/PDF/file with capped 2MB Range (206) & thumbs."""
        resolved = await _authorize_conversation_file(
            path, conversation_id, project_id, allow_rules_skills_md=True
        )

        kind = classify_file_kind(resolved)
        if thumb and kind == "image":
            thumb_file = await asyncio.to_thread(ensure_image_thumbnail, resolved, cfg.thumbs_dir)
            if thumb_file is not None:
                return FileResponse(
                    thumb_file,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )

        if thumb and kind == "video":
            vthumb = await asyncio.to_thread(ensure_video_thumbnail, resolved, cfg.thumbs_dir)
            if vthumb is not None:
                return FileResponse(
                    vthumb,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )
            raise HTTPException(status_code=404, detail="视频封面暂不可用")

        if not download and resolved.suffix.lower() in (".heic", ".heif"):
            jpg_file = await asyncio.to_thread(ensure_heic_jpeg, resolved, cfg.thumbs_dir)
            if jpg_file is not None:
                return FileResponse(
                    jpg_file,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )

        mime = guess_mime_type(resolved)
        headers = {
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": build_content_disposition(resolved.name, download=download),
        }
        if not download and kind in ("video", "audio"):
            return build_capped_range_response(
                request,
                resolved,
                media_type=mime,
                headers=headers,
            )
        return FileResponse(resolved, media_type=mime, headers=headers)

    @app.post("/api/preview/video/open")
    async def open_video_preview_bundle(
        body: VideoOpenRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Single-RTT video opener: returns file info, native raw ticket, and ready HLS stream in one call."""
        resolved = await _authorize_conversation_file(
            body.path, body.conversation_id, body.project_id, allow_rules_skills_md=False
        )
        info = await asyncio.to_thread(build_file_info, resolved)
        if info["kind"] != "video":
            raise HTTPException(status_code=415, detail="该文件不是视频文件")

        raw_ticket = preview_tickets.issue(resolved, mode="raw")
        hls_payload: Optional[dict[str, Any]] = None
        if body.prefer_hls and info.get("video_recommend_smooth") and info.get("video_hls_available"):
            try:
                job_info = await asyncio.to_thread(video_mgr.start_or_get_hls, resolved)
                hls_ticket = preview_tickets.issue_hls(job_info["job_dir"], resolved.name)
                hls_payload = {
                    **hls_ticket,
                    "state": job_info["state"],
                    "ready_segments": job_info["ready_segments"],
                }
            except HTTPException:
                hls_payload = None

        return {
            "info": info,
            "native_url": raw_ticket["url"],
            "hls": hls_payload,
        }

    @app.post("/api/preview/video/hls")
    async def start_video_hls_stream(
        body: VideoHlsRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Start or reuse Apple Silicon 1s-segment HLS live transcoding for instant iOS playback."""
        resolved = await _authorize_conversation_file(
            body.path, body.conversation_id, body.project_id, allow_rules_skills_md=False
        )
        if classify_file_kind(resolved) != "video":
            raise HTTPException(status_code=415, detail="该文件不是视频文件")

        job_info = await asyncio.to_thread(video_mgr.start_or_get_hls, resolved)
        ticket_info = preview_tickets.issue_hls(job_info["job_dir"], resolved.name)
        return {
            **ticket_info,
            "state": job_info["state"],
            "ready_segments": job_info["ready_segments"],
        }

    @app.api_route("/api/preview/hls/{ticket}/{asset:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_video_hls_asset(request: Request, ticket: str, asset: str) -> Response:
        """Serve ephemeral-ticket HLS playlist (index.m3u8) and immutable 2s `.ts` segments."""
        candidate = preview_tickets.resolve_hls_asset(ticket, asset)
        if candidate.name == "index.m3u8":
            text = await asyncio.to_thread(candidate.read_text, encoding="utf-8", errors="ignore")
            is_done = "#EXT-X-ENDLIST" in text
            # Force Apple AVFoundation to start playback at t=0 even while EVENT transcoding
            # is still appending segments (otherwise iOS seeks to the live edge!).
            if not is_done and "#EXT-X-START:" not in text:
                if "#EXT-X-PLAYLIST-TYPE:EVENT" in text:
                    text = text.replace(
                        "#EXT-X-PLAYLIST-TYPE:EVENT",
                        "#EXT-X-PLAYLIST-TYPE:EVENT\n#EXT-X-START:TIME-OFFSET=0,PRECISE=YES",
                        1,
                    )
                elif "#EXT-X-MEDIA-SEQUENCE:" in text:
                    text = text.replace(
                        "#EXT-X-MEDIA-SEQUENCE:0",
                        "#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-START:TIME-OFFSET=0,PRECISE=YES",
                        1,
                    )
            cache_header = (
                "private, max-age=3600"
                if is_done
                else "no-store, no-cache, must-revalidate, max-age=0"
            )
            payload_bytes = text.encode("utf-8")
            resp_headers = {
                "Cache-Control": cache_header,
                "Content-Length": str(len(payload_bytes)),
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex, nofollow",
            }
            if request.method.upper() == "HEAD":
                return Response(
                    content=b"",
                    media_type="application/vnd.apple.mpegurl",
                    headers=resp_headers,
                )
            return Response(
                content=payload_bytes,
                media_type="application/vnd.apple.mpegurl",
                headers=resp_headers,
            )
        return FileResponse(
            candidate,
            media_type="video/mp2t",
            headers={
                "Cache-Control": "private, max-age=86400",
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex, nofollow",
            },
        )

    @app.api_route("/api/files/video/smooth", methods=["GET", "HEAD"])
    async def get_smooth_mp4_video(
        request: Request,
        path: str = Query(...),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> Response:
        """Fallback 720p faststart MP4 stream for desktop browsers without native HLS support."""
        resolved = await _authorize_conversation_file(
            path, conversation_id, project_id, allow_rules_skills_md=False
        )
        if classify_file_kind(resolved) != "video":
            raise HTTPException(status_code=415, detail="该文件不是视频文件")
        smooth_mp4 = await asyncio.to_thread(video_mgr.ensure_smooth_mp4, resolved)
        return build_capped_range_response(
            request,
            smooth_mp4,
            media_type="video/mp4",
            headers={
                "Cache-Control": "private, max-age=86400",
                "Content-Disposition": build_content_disposition(
                    f"{resolved.stem}_720p.mp4", download=False
                ),
            },
        )

    @app.get("/api/files/pdf/page")
    async def get_pdf_rendered_page(
        path: str = Query(...),
        page: int = Query(default=1, ge=1),
        dpi: int = Query(default=144, ge=72, le=220),
        conversation_id: str = Query(default=""),
        project_id: str = Query(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> FileResponse:
        """Mac-side on-demand PDF page rasterizer (Scheme A): zero heavy pdf.js on phone."""
        resolved = await _authorize_conversation_file(
            path, conversation_id, project_id, allow_rules_skills_md=False
        )
        if resolved.suffix.lower() != ".pdf":
            raise HTTPException(status_code=415, detail="该文件不是 PDF 文档")
        page_jpg = await asyncio.to_thread(
            render_pdf_page,
            resolved,
            page=page,
            thumbs_dir=cfg.thumbs_dir,
            dpi=dpi,
        )
        return FileResponse(
            page_jpg,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.post("/api/preview/ticket")
    async def issue_preview_ticket(
        body: PreviewTicketRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Issue an ephemeral ticket for sandboxed HTML relative assets or Safari native handoff."""
        resolved = await _authorize_conversation_file(
            body.path, body.conversation_id, body.project_id, allow_rules_skills_md=True
        )
        return preview_tickets.issue(resolved, mode=body.mode)

    @app.get("/api/preview/html/{ticket}/{subpath:path}", include_in_schema=False)
    async def serve_html_preview_asset(ticket: str, subpath: str) -> FileResponse:
        """Serve a ticket-scoped HTML page and its sibling relative CSS/JS/image assets safely."""
        candidate = preview_tickets.resolve_html_asset(ticket, subpath)
        mime = guess_mime_type(candidate)
        return FileResponse(
            candidate,
            media_type=mime,
            headers={
                "Cache-Control": "private, no-store",
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex, nofollow",
                "Access-Control-Allow-Origin": "*",
            },
        )

    @app.api_route("/api/preview/raw/{ticket}/{filename:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_raw_preview_ticket(
        request: Request,
        ticket: str,
        filename: str,
        download: bool = Query(default=False),
    ) -> Response:
        """Serve a single ticket-authorized file for Safari native viewer or download."""
        _ = filename
        rec = preview_tickets.resolve_raw_file(ticket)
        mime = guess_mime_type(rec.entry_path)
        headers = {
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow",
            "Content-Disposition": build_content_disposition(rec.filename, download=download),
        }
        if not download and classify_file_kind(rec.entry_path) in ("video", "audio"):
            return build_capped_range_response(
                request,
                rec.entry_path,
                media_type=mime,
                headers=headers,
            )
        return FileResponse(rec.entry_path, media_type=mime, headers=headers)

    # ---------- Multi-modal Attachments & Media Thumbnails ----------

    @app.post("/api/attachments/upload")
    async def upload_attachments(
        files: list[UploadFile] = File(...),
        project_id: str = Form(default=""),
        conversation_id: str = Form(default=""),
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        target_project_id = project_id
        project_folder = ""
        if conversation_id:
            if await _resolve_conversation_engine(conversation_id) == "codex":
                conv = await asyncio.to_thread(codex_store.get_conversation, conversation_id)
                if conv:
                    project_folder = str(conv.get("cwd") or "")
                    if not target_project_id:
                        target_project_id = str(conv.get("project_id") or "")
            elif not target_project_id:
                conv = await asyncio.to_thread(store.get_conversation, conversation_id)
                if conv:
                    target_project_id = conv.get("project_id", "")

        if not project_folder and target_project_id:
            proj = await asyncio.to_thread(store.get_project, target_project_id)
            if not proj:
                proj = await asyncio.to_thread(codex_store.get_project, target_project_id)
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

    @app.post("/api/attachments/reattach")
    async def reattach_attachments(
        body: ReattachFilesRequest,
        _device: dict[str, Any] = Depends(require_auth),
    ) -> dict[str, Any]:
        """Zero-bandwidth re-attach of existing authorized conversation files for mobile re-edit."""
        target_project_id = body.project_id.strip()
        cid = body.conversation_id.strip()
        if not target_project_id and cid:
            conv = await asyncio.to_thread(store.get_conversation, cid)
            if conv:
                target_project_id = str(conv.get("project_id") or "")

        restored: list[dict[str, Any]] = []
        skipped: list[str] = []
        seen_paths: set[str] = set()
        for raw_p in (body.paths or [])[:12]:
            clean_p = (raw_p or "").strip()
            if not clean_p or clean_p in seen_paths:
                continue
            seen_paths.add(clean_p)
            try:
                resolved = await _authorize_conversation_file(
                    clean_p, cid, target_project_id, allow_rules_skills_md=True
                )
                rec = await asyncio.to_thread(
                    register_existing_attachment,
                    resolved,
                    settings=cfg,
                    project_id=target_project_id,
                    conversation_id=cid,
                )
                await asyncio.to_thread(store.save_attachment_record, rec)
                restored.append(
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
            except HTTPException:
                skipped.append(clean_p)
        return {"attachments": restored, "skipped": skipped}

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

        mime = guess_mime_type(resolved)
        if thumb and classify_file_kind(resolved) == "image":
            thumb_file = await asyncio.to_thread(ensure_image_thumbnail, resolved, cfg.thumbs_dir)
            if thumb_file is not None:
                return FileResponse(
                    thumb_file,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )

        if resolved.suffix.lower() in (".heic", ".heif"):
            jpg_file = await asyncio.to_thread(ensure_heic_jpeg, resolved, cfg.thumbs_dir)
            if jpg_file is not None:
                return FileResponse(
                    jpg_file,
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

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_pwa(full_path: str, request: Request) -> Response:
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
            if _is_within(candidate, web_dist.resolve()) and candidate.is_file():
                headers: dict[str, str] = {}
                if rel.startswith("assets/"):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                    # Serve pre-compressed .br / .gz sidecars with zero live compression CPU
                    if candidate.suffix.lower() in (".js", ".mjs", ".css", ".svg", ".json", ".wasm"):
                        ae = request.headers.get("accept-encoding") or ""
                        mime = guess_mime_type(candidate)
                        if _accepts_encoding(ae, "br"):
                            br_file = candidate.with_name(candidate.name + ".br")
                            if br_file.is_file():
                                headers["Content-Encoding"] = "br"
                                headers["Vary"] = "Accept-Encoding"
                                return FileResponse(br_file, media_type=mime, headers=headers)
                        if _accepts_encoding(ae, "gzip"):
                            gz_file = candidate.with_name(candidate.name + ".gz")
                            if gz_file.is_file():
                                headers["Content-Encoding"] = "gzip"
                                headers["Vary"] = "Accept-Encoding"
                                return FileResponse(gz_file, media_type=mime, headers=headers)
                elif rel in ("sw.js", "manifest.webmanifest"):
                    headers = no_store_headers
                return FileResponse(candidate, headers=headers)
            # Never serve index.html (200 text/html) for missing static JS/CSS/media assets;
            # returning 404 lets SW avoid poisoning asset caches and lets lazy chunk retry recover cleanly.
            if rel.startswith("assets/") or rel.lower().endswith(
                (".js", ".mjs", ".css", ".map", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff2", ".webmanifest")
            ):
                raise HTTPException(status_code=404, detail="Static asset not found")

        index_file = web_dist / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=503, detail="web/dist/index.html 缺失")
        try:
            ist = index_file.stat()
            etag = f'W/"idx-{ist.st_mtime_ns}-{ist.st_size}"'
            inm = (request.headers.get("if-none-match") or "").strip()
            if inm and (inm == etag or etag in inm):
                return Response(status_code=304, headers={**no_store_headers, "ETag": etag})
            return FileResponse(index_file, headers={**no_store_headers, "ETag": etag})
        except OSError:
            return FileResponse(index_file, headers=no_store_headers)

    return app


app = create_app()
