# Changelog

All notable changes to **Antigravity Mobile Remote** are documented in this file.

## [v2.0.0] - 2026-12-13

### Codex Dual-Workbench Integration (Strict Engine Isolation)
- **Read-Only Codex SQLite WAL Indexer (`server/app/indexer/codex_store.py`)**:
  - Reads `~/.codex/state_5.sqlite` and `~/.codex/thread_history_1.sqlite` strictly in read-only mode (`mode=ro`, `PRAGMA query_only=ON`) so it never contends with Codex Desktop App / CLI writes.
  - Maps all Codex projects, top-level threads, structured turns/items (`userMessage`, `agentMessage`, `reasoning`, `commandExecution`, `fileChange`, `mcpToolCall`, `webSearch`, `plan`, `imageView`, `imageGeneration`, `subAgentActivity`, `contextCompaction`), active subagents, and exact O(1) tail `last_token_usage` context window percentages from rollout JSONL logs.
- **Official `codex app-server` JSON-RPC Bridge (`server/app/adapters/codex_bridge.py`, `server/app/main.py`, `server/app/watchers.py`, `server/app/config.py`)**:
  - On-demand persistent `codex app-server --listen stdio://` bridge supporting `thread/start`, `thread/resume`, `turn/start`, mid-turn `turn/steer`, instant `turn/interrupt`, `thread/compact/start`, `thread/archive` / `unarchive`, `thread/name/set`, merged `model/list`, Codex skills discovery, and native `localImage` multimodal uploads.
  - Real-time streaming delta overlay with 60ms coalescing through the shared `ConversationStreamHub` SSE pipeline, plus native mobile routing for Codex command/file/permission approvals (`ApprovalModal`) and completion Web Push notifications.
- **Isolated Dual-Workbench PWA (`App.tsx`, `HomeView.tsx`, `NewChatSheet.tsx`, `ModelPickerSheet.tsx`, `ChatView.tsx`, `cache.ts`, `api.ts`)**:
  - Adds a Liquid Glass segmented workbench switcher (`Antigravity` | `Codex`) on the Home header with isolated IndexedDB caches, ETag keys, projects, conversation lists, models, and skills.
  - Supports Codex reasoning effort (`low` / `medium` / `high` / `xhigh` / etc.) and per-thread approval policy overrides (`Follow Mac config` / `On Request` / `Strict` / `Auto`) in both New Chat and in-chat Model Picker.

### Interactive Mobile Question Modal (Antigravity & Codex)
- **Dual-Engine Multi-Choice Prompt Routing (`server/app/events.py`, `server/app/main.py`, `plugin/hooks/remote_question.py`, `plugin/hooks.json.example`, `web/src/components/QuestionModal.tsx`)**:
  - Routes Antigravity `ask_question` (via zero-overhead `.mobile_online`-guarded `PreToolUse` hook with instant desktop fallback when offline) and Codex `item/tool/requestUserInput` into a centered iOS Liquid Glass multi-choice modal with single/multi-select, recommended badges, custom "Other" 16px input, countdown timer, and one-tap handoff back to Mac.

### Inline Text Selection Commenting (Desktop Parity)
- **Thumb-Zone Selection Commenting & Multi-Comment Queue (`web/src/components/SelectionCommentBar.tsx`, `ChatView.tsx`, `DocViewerSheet.tsx`)**:
  - Long-press text selection inside chat turns or the Markdown/code Document Viewer reveals a thumb-zone Liquid Glass action bar above the composer (avoiding iOS/Android native Copy menus) with **Comment** and **Quote** actions.
  - Supports queuing multiple inline comments with edit/delete chips before compiling structured Markdown annotations into the outgoing message for both Antigravity and Codex.
  - Bumped Service Worker shell cache to `agy-mobile-shell-v12.30` and verified **46/46 backend tests**, `pnpm build`, `impeccable detect`, and `agy plugin validate --strict`.

## [v1.9.0] - 2026-12-09

### Full Android PWA Adaptation (Zero iOS Regression)
- **System Back Button & Gesture Navigation Stack (`web/src/lib/backStack.ts`, `App.tsx`, `HomeView.tsx`, `ChatView.tsx`)**:
  - Added a LIFO browser-history back stack (`useBackHandler`) so Android hardware/virtual Back and full-screen edge-back gestures dismiss the topmost layer one step at a time (Lightbox → Media Preview → Doc Viewer → Files / Model / Skill / New Chat sheets → Status Drawer / Notifications → ChatView → HomeView) instead of exiting the standalone PWA.
  - On Android, shifted the custom 120fps rAF right-swipe zone to `24–96 px` to leave `0–23 px` clear for native OS edge-back gestures; iOS keeps the exact `0–72 px` zone untouched.
- **Software Keyboard & `visualViewport` Parity (`web/index.html`, `App.tsx`)**:
  - Added `interactive-widget=resizes-visual` and `<meta name="mobile-web-app-capable" content="yes" />` alongside a `window.resize` listener and safe minimum height clamp in `syncVisualViewport()`.
- **Runtime Video HLS Fallback to 540p Smooth MP4 (`MediaPreviewSheet.tsx`)**:
  - Added `hlsRuntimeFailed` automatic recovery so Android browsers that report `canPlayType("application/vnd.apple.mpegurl") === "maybe"` yet fail live `EVENT` `.m3u8` playback fall back seamlessly to the server-rendered 540p smooth MP4 stream without surfacing an error state.
- **Platform-Aware Device Names, Icons, Copy & LAN Ordering (`web/src/lib/platform.ts`, `PairingView.tsx`, `FaceIdLockScreen.tsx`, `HomeView.tsx`, `i18n.tsx`)**:
  - Auto-populates default device names by platform (`My Android` / `我的 Android`, `My iPad`, `My iPhone`), swaps to a `<Fingerprint />` icon and biometric copy on Android while preserving authentic Face ID copy on iOS, clarifies HTTPS + FCM requirements for Android Web Push, and displays direct Wi-Fi LAN IP URLs ahead of mDNS `.local` on Android.
- **One-Tap Chromium PWA Install & Low-End GPU Blur Tier (`App.tsx`, `HomeView.tsx`, `index.css`, `sw.js`)**:
  - Captures `beforeinstallprompt` / `appinstalled` to expose a native one-tap **Install App** row inside the Home status drawer (verified natively on Android 16 API 36 Chrome `133`).
  - Added `Noto Sans SC` / `Roboto` font fallbacks and a lighter `backdrop-filter` blur tier (`html.agy-android-lite`) for budget Android devices (`<= 4 GB` RAM or `<= 4` CPU cores).
  - Bumped Service Worker shell cache to `agy-mobile-shell-v12.27` (`192.38 KB` total Brotli across all 12 assets, only `+1.62 KB` over `v1.8.0`).

### Sync Reliability Fix (Included from `f2e79b2`)
- **Transient LS Timeout Guard & `deep_sync` Backoff Retry (`store.py`, `main.py`, `test_perf_engine.py`)**:
  - Added `O(1)` `store.has_any_conversations()` and `_should_sync_only_existing()` so a transient Language Server timeout during plugin hot-reload never imports unindexed historical subagent directories from `brain/` when the local SQLite cache is already populated (offline cold start on empty DB remains intact).
  - Raised `deep_sync` per-page timeout to `25 s`, added explicit `complete` status, and updated `_background_sync_loop()` to retry failed/incomplete online `deep_sync` calls with `60 s → 120 s → 240 s → 300 s` exponential backoff instead of waiting 6 hours (**39/39 backend tests passing**).

## [v1.8.0] - 2026-12-08

### First-Principles Full-Stack Performance Engine
- **Incremental Transcript Tail Engine & `orjson` (`tail_engine.py`, `json_fast.py`, `transcript_parser.py`, `subagent_tracker.py`)**:
  - Replaced full-file transcript re-reads with `TranscriptTailEngine` (32-entry LRU, `os.pread` incremental delta reads, partial-line safety, inode/truncation auto-rebuild, sparse `transcript_full.jsonl` offset index with single-line hydration, lazy `referenced_paths`, and position-indexed maps supporting non-monotonic rollback `step_index`).
  - Integrated `orjson==3.13.0` (with stdlib JSON fallback and `FastJSONResponse`) and shared incremental tail state directly with `subagent_tracker.py`.
  - Added slim step payloads (`slim=true`, `include_thinking=false`, `before_step` pagination) and dedicated lazy endpoint `GET /api/conversations/{id}/steps/{step_index}/thinking`.
- **Native macOS `kqueue` Watchers & Shared SSE Fan-Out (`watchers.py`, `main.py`, `events.py`)**:
  - Replaced idle polling with BSD `select.kqueue()` file/directory event watchers for transcript updates and desktop `annotations/*.pbtxt` read-sync.
  - Built single-producer `ConversationStreamHub` sharing one parse across concurrent SSE viewers (`2.11 ms` measured fan-out across 100 subscribers), with frame caching, `state_gen` ordering, and bounded queue backpressure (`None` sentinel teardown on `QueueFull`).
  - Switched background reconciliation to event-driven hooks/kqueue wakeups with 300s quick fallback and 6h deep fallback.
- **Persistent SQLite WAL Pool, Diff-Gated Writes & `GET /api/bootstrap` (`store.py`, `desktop_bridge.py`, `main.py`, `config.py`, `auth.py`)**:
  - Upgraded `ConversationIndexStore` to 1 persistent write connection + bounded 4-connection read-only WAL pool (`cache_size=-32000`, `mmap_size=64MB`, `wal_autocheckpoint=400`), diff-gated `sync_projects()` / `merge_live_conversations()`, and SQL window-function `list_grouped_by_project()`.
  - Added unified `GET /api/bootstrap` combining conversations, project groups, projects, and system status behind a thread-safe `_RevisionSnapshotCache` with weak `blake2b` ETag/`304 Not Modified` support and pre-gzipped bytes.
  - Clamped `ConversationService/ListConversations` `pageSize <= 50` with `parentConversationId: ""` (avoiding the `4.1–6.7 s` latency cliff measured at `pageSize=100`), added persistent `httpx.AsyncClient(trust_env=False)`, `ContextVar`-isolated `last_list_was_complete`, cached `detect_lan_ipv4()` (30s TTL) & `runtime_ls.json` `(mtime_ns, size)` lookups, and deferred `last_seen_at` writes on `async def require_auth`.
  - Added `uvloop`/`httptools` startup config and quiet access-log filtering for health/stop-status probes in `run.py`, streaming 1 MB attachment uploads with `BaseException` `.part` cleanup, single-flight media thumbnail locks + 800-file/200 MB LRU eviction, cached `ffmpeg` binary discovery with synchronous `os.close(fd)` range cleanup, and 60s cached 8 KB-capped skill frontmatter reads.
- **Sentinel-Guarded Low-Latency Hooks (`hooks.json.example`, `install.sh`, `plugin/hooks/*.py`)**:
  - Split `PreToolUse` with `.stop_active` & `.bridge_alive` sentinel fast paths (plus `\uXXXX` escape-aware shell `case` pre-filter for `run_command`) and replaced `urllib.request` with raw loopback `socket` HTTP/1.1 with CRLF/status/chunked hardening.
  - Updated `install.sh` to render `hooks.json` directly from `hooks.json.example`.
- **Precompressed Brotli/Gzip Assets & Faster PWA Reload/Sync (`precompress.mjs`, `sw.js`, `App.tsx`, `HomeView.tsx`, `api.ts`, `cache.ts`)**:
  - Added zero-dependency Node `zlib` precompressor (`web/scripts/precompress.mjs`, integrated into `pnpm build` and `scripts/build_release.py`): compresses all 12 static assets from `766.16 KB` raw down to **`190.76 KB` Brotli (`-75.1%`)** / `223.16 KB` Gzip (`-70.9%`), served via `GET`/`HEAD` negotiation in `serve_pwa()`.
  - Added `React.memo` background render isolation on `HomeView.tsx`, structural sharing on `buildDisplayTurns`, `NonSSEGZipMiddleware` honoring `gzip;q=0`, and Network-First SW navigation (`agy-mobile-shell-v12.26`) with a 1,200 ms timeout fallback (bypassed on explicit `/?_r=` hard reloads).
  - Optimized hard-reload & pull-to-refresh over high-RTT tunnels: `handleHardReload` now preserves immutable `agy-mobile-assets-v2` bundles (reusing `119.76 KB` Brotli / `69.6%` of initial entry chunks across unchanged vendor releases), removes the duplicate `fetch('/?_r=...')` round-trip, activates waiting Service Workers directly (`450 ms` cap), shrinks SW `install` precache to `["/"]` only (caching icons lazily in `agy-mobile-assets-v2`), and defers/throttles (60s) `reg.update()` after pull-to-refresh finishes.

### UX & Readability Upgrades
- **One-Card-Per-Turn & Compact 3-Layer Step Disclosure (`stepTrace.ts`, `ChatView.tsx`, `ChatTurnItem.tsx`, `i18n.tsx`)**:
  - Collapsed all intermediate assistant progress updates within a single user turn into the final reply card (no more sprawling multi-card progress runs or dangling empty trace cards on interrupted turns), while still keeping the latest progress note live as the card body during active runs.
  - Filtered pure internal bookkeeping/wait tools (`update_focus`, `update_steps`, `read_board`, `swarm_wait`, `manage_task`, `list_plugin_accounts`) into a compact folded-count label, grouped substantive tools into localized category chips (`×N`), capped default visible tool details to the latest 4 lines and progress notes to the latest 2 previews (expanding to full Markdown on tap), separated reasoning into a lazy sub-toggle (capped at 4 concurrent `/thinking` requests, latest 3 parts shown by default), and auto-expanded traces when in-chat search hits folded content.

### Reliability & Self-Healing Hardening
- **Settings Isolation Guard & External SQLite Auto-Heal (`config.py`, `store.py`, `main.py`, `test_perf_engine.py`)**:
  - Added `Settings.__post_init__` to automatically rebind default production paths (`db_path`, `auth_path`, `runtime_ls_path`, `fallback_inbox_dir`, `thumbs_dir`, `brain_dir`, `projects_dir`) whenever callers override root directories via `dataclasses.replace(load_settings(), ...)`, while honoring explicit custom paths.
  - Added microsecond `PRAGMA data_version` detection in `ConversationIndexStore` to invalidate stale in-memory signature caches, bump ETag `revision`, and trigger automatic background `deep_sync` recovery whenever an external connection writes to `index.db`.
  - Expanded backend regression suite from 19 to **38 passing tests** (19 new performance, concurrency, rollback, hook-security, and self-healing tests in `server/tests/test_perf_engine.py`).

## [v1.7.0] - 2026-12-07

### Highlights & Upgrades
- **Multi-Image Horizontal Swipe Lightbox (`ImageLightbox.tsx`, `MediaPreviewSheet.tsx`, `ChatView.tsx`)**:
  - Rebuilt fullscreen image viewer as a 3-slot horizontal carousel with gesture direction locking (swipe vs. drag-to-dismiss vs. pinch/pan zoom), neighbor preloading, `N / M` counter pill + pagination dots, and desktop arrow-key navigation.
  - Wired across user photo bubbles, AI reply 4:3 thumbnail galleries, pending uploads, and zoomed PDF pages in `MediaPreviewSheet`.
- **Mobile Dual-Brake Stop Button (`main.py`, `events.py`, `desktop_bridge.py`, `remote_approval.py`, `hooks.json.example`, `ChatView.tsx`, `ChatTurnItem.tsx`)**:
  - Added `POST /api/conversations/{id}/stop` and `<1ms` loopback `GET /api/hooks/stop-status/{id}` arming both a `PreToolUse` hard-brake and a high-priority invisible stop signal via `agentapi send-message` (hidden from user chat bubbles, with a 4s `PreInvocation` grace guard against self-clearing).
  - Expanded `PreToolUse` matcher to `run_command|write_file|edit_file|invoke_subagent|run_workflow|call_mcp_tool` with a `<3ms` fast allow path for non-shell tools when not stopped, and normalized `RUN_STATE_CANCELLING` across step fetches & SSE streams.
  - Added two UI triggers: the bottom circular Send CTA transforms into a **red square Stop button** while running with an empty draft, alongside a compact red **`■ Stop`** pill inside `LiveProgressCard` even while drafting a follow-up message.
- **Re-Edit & Recall with Zero-Upload Attachment Reuse (`attachments.py`, `main.py`, `api.ts`, `ChatTurnItem.tsx`, `ChatView.tsx`)**:
  - Added `POST /api/attachments/reattach` (`register_existing_attachment`) to reuse already-authorized local files/inbox uploads with zero copy and zero re-upload bandwidth while preserving thumbnails and strict access checks.
  - Added whisper-light **Re-edit (`重新编辑`)** / **Stop & edit (`停止并重编`)** pills under user turns and **Recall & edit (`撤回重编`)** on optimistic pending bubbles to restore original text plus all original images, PDFs, and files back into the composer.

### Critical Bug Fixes
- **4-Layer Lazy-Chunk Poisoning Fix & `.docx`/`.xlsx`/`.zip` Link Support (`main.py`, `sw.js`, `lazyRetry.ts`, `App.tsx`, `ChatView.tsx`, `markdown.ts`)**:
  - Fixed `serve_pwa()` returning `200 text/html` (`index.html`) for deleted hashed JS/CSS assets after hot rebuilds—now returns proper `HTTP 404`.
  - Bumped Service Worker to `agy-mobile-shell-v12.23` and `agy-mobile-assets-v2` (auto-purging legacy `v1` caches) and blocked caching any `text/html` response under `/assets/`.
  - Added `lazyWithChunkRetry` (single cache-busted reload with 15s loop guard) and `SheetErrorBoundary` across all 7 lazy-loaded sheets so taps never silently freeze after updates.
  - Routed `kind === "other"` local `file://` links (`.docx`, `.xlsx`, `.zip`, etc.) into clickable preview/download chips instead of inert `file://` anchors on iOS Safari.
- **Root-Cause 403 Fix for PDF & Markdown Links (`store.py`, `media_preview.py`, `docs_reader.py`, `main.py`)**:
  - Upgraded `sync_projects()` with recursive `_extract_resource_folders()` to support Antigravity's nested `gitFolder.folderUri` project schema (plus automatic re-sync when a project's folders are empty).
  - Replaced truncated 500-step fallback scanning with `extract_transcript_file_references()` streaming across full `transcript_full.jsonl` + `transcript.jsonl` (supporting unencoded spaces in Markdown links, attachments, and tool-call path arguments).
  - Added macOS APFS Unicode NFC/NFD normalization in `resolve_authorized_path()` to eliminate sporadic 403 errors on non-ASCII filenames (19/19 backend tests passing).

## [v1.6.0] - 2026-12-06

### Highlights & Upgrades
- **Long-Chat Rendering Isolation & 3.2× Lighter Cold Boot (`ChatTurnItem.tsx`, `MarkdownBlock.tsx`, `vite.config.ts`, `App.tsx`, `sw.js`)**:
  - Extracted memoized `ChatTurnItem` and isolated `LiveProgressCard` (with its own 1-second stopwatch) out of `ChatView.tsx` and wrapped `MarkdownBlock` in `React.memo`, paired with `.agy-turn-virtual` (`content-visibility: auto; contain-intrinsic-size: auto 180px`) on older turns so typing, scrolling, and live execution ticks never re-render the full chat history.
  - Added Vite `manualChunks` (`vendor-react`, `vendor-motion`, `vendor-ui`), cutting the main app entry chunk from `633.7 KB` (`189.7 KB` gzip) down to **`198.0 KB` (`56.2 KB` gzip)**, lazy-loaded all 7 secondary sheets with sticky mount flags, and introduced persistent `agy-mobile-assets-v1` (48-entry cap) caching in Service Worker (`agy-mobile-shell-v12.21`).
- **Zero-Wait Conversation Prefetch (`api.ts`, `HomeView.tsx`, `ChatView.tsx`, `main.py`)**:
  - Added single-flight `prefetchSteps` / `consumePrefetchedSteps` (8s TTL, 4-entry LRU cap) triggered on `onPointerDown` with instant-click deduplication and `mark_read=false` so scrolling past unread rows never falsely clears unread indicators while genuine taps open instantaneously.
- **High-Frequency Mobile Micro-UX (`ChatTurnItem.tsx`, `ChatView.tsx`, `quickPhrases.ts`, `i18n.tsx`)**:
  - Added a 1-tap **Quote (`引用`)** pill next to Copy Reply that inserts a clean `> ` excerpt into the composer and focuses it automatically.
  - Added zero-bloat in-memory **in-chat search** inside the collapsible top menu (`16px` input, live `1/N` match counter, `↑/↓` jump navigation, active blue highlight ring, and a compact floating navigator when the menu collapses).
  - Added customizable **Quick Prompts (`常用指令`)** inside the existing `+` popover (up to 8 localStorage-persisted pills with inline add/delete management and zero extra toolbar clutter).
- **0.5s Automatic Desktop-to-Mobile Unread Synchronization (`events.py`, `main.py`, `test_stage1.py`)**:
  - Added a zero-idle-I/O, strictly read-only background watcher (`_desktop_read_sync_loop`, 0.5s tick with `mtime_ns` caching) inspecting `~/.gemini/antigravity/annotations/<cid>.pbtxt` (`last_user_view_time` & `archival_status_timestamp`) against sub-second `created_at_ts` (derived from `transcript.jsonl` `mtime`).
  - Clicking/viewing an unread conversation on Mac Desktop—even without sending a follow-up prompt—automatically clears iPhone bell counts and Home green dots within `~0.5s` via event-loop-safe SSE `notifications_read`, reconciles immediately on wake/init/refresh, and skips phantom alerts & APNs pushes when Desktop has already viewed the finished reply (17/17 backend tests passing).
- **Original iOS 27 Liquid Glass Baby Manta Icon Set (`web/public/*`, `plugin/assets/logo.svg`, `web/index.html`, `manifest.webmanifest`)**:
  - Designed and optically recentered an original, full-bleed iOS 27 Liquid Glass Baby Manta icon (Concept 7B) across `apple-touch-icon.png` (`180×180`), `icon-192.png` (`192×192`), `icon-512.png` (`512×512`), `favicon-32.png` (`32×32` squircle), `icon.svg`, and `plugin/assets/logo.svg` with cache-busting `?v=7b` tags.

## [v1.5.0] - 2026-12-05

### Highlights & Upgrades
- **Zero-Bloat Multi-Modal Media Preview & Apple Silicon 540p HLS Live Streaming (`media_preview.py`, `video_stream.py`, `MediaPreviewSheet.tsx`)**:
  - Added lazy-loaded Liquid Glass preview sheet (`6.38 KB` gzip chunk, zero new npm/pip dependencies) across AI replies, attachment bubbles, and modified files: supports images/HEIC, Mac-rendered PDF pages (`pdftoppm`/`pdfinfo` Scheme A with 260-page LRU cache), sandboxed HTML previews with relative sibling assets via ephemeral tickets, and audio/video playback.
  - Built Apple Silicon `h264_videotoolbox` + `aac_at` **540p (960px) 24fps `650k` 2s independent-segment HLS** (`~720 kbps` total, 3.5× smaller than 720p and safely under mobile Cloudflare Tunnel throughput, generating 2 segments in `~0.6s`) plus single-RTT `/api/preview/video/open`, `<1ms` fast-path file auth, `2 MB` capped HTTP `206` Range streaming, background single-flight prewarm for the first large video in a new reply, `GET + HEAD` route support, and automatic `#EXT-X-START:TIME-OFFSET=0,PRECISE=YES` injection on in-progress `EVENT` playlists so iOS AVFoundation always starts at `0:00`.
  - Eliminated Frame-0 raw MP4 hijacking via strict `loadedPath === path` gating and introduced an isolated `ManagedVideoPlayer` that synchronously runs `pause(); removeAttribute("src"); load()` on close/switch to abort zombie iOS `.ts` downloads immediately, with a crisp one-tap Play fallback when iOS blocks unmuted async autoplay.
- **Scheme A Bottom Liquid Glass Media Gallery (`markdown.ts`, `MarkdownBlock.tsx`, `index.css`)**:
  - Kept prose clean with compact inline media chips while automatically rendering a deduplicated 1-column / 2-column 4:3 Liquid Glass thumbnail gallery (with cached JPEG image/video posters and frosted play badges) below each assistant reply.
- **In-Chat Model Switching, Live Subagent Cards & Minimalist `+` Composer (`desktop_bridge.py`, `subagent_tracker.py`, `ModelPickerSheet.tsx`, `ChatView.tsx`)**:
  - Enabled switching models directly inside any active conversation via Sidecar-native `agentapi send-message --as-user --model=<id>`.
  - Added real-time parent-scoped active subagent tracking (top-bar `· N subagents running` badge + nested running subagent cards in the live progress panel) and consolidated Photos / Files / Skills into a minimalist `+` popover next to the model picker pill and circular SVG context progress ring.
- **Root-Cause Subagent Leak Fix (`store.py`, `main.py`)**:
  - Extended `extract_parent_conversation_id()` to catch `run_workflow` children via `rootConversationId != id`, restricted online `sync_transcripts(only_existing=True)` from re-inserting orphan `brain/` subagent folders, and added authoritative `deep_sync()` pruning to keep mobile lists 1:1 aligned with desktop.
- **Seamless Wi-Fi ↔ 5G Handoff & Zero-502 Keep-Alive (`run.py`, `main.py`, `api.ts`, `App.tsx`, `ChatView.tsx`, `sw.js`)**:
  - Raised Uvicorn `timeout_keep_alive=120` (exceeding `cloudflared`'s 90s origin pool timeout) to eliminate intermittent `http: server closed idle connection` 502 drops.
  - Upgraded both SSE streams to flush an immediate initial `event: ping` and use strict wall-clock 8-second heartbeats (immune to desktop LS latency drift).
  - Unified frontend SSE management under `createResilientEventSource` with a 2.8s silent handoff grace window (zero "Reconnecting" flicker on normal Wi-Fi ↔ 5G switches), 6.5s hung-`CONNECTING` fast recovery, 350ms post-`online` route-settle debounce, exponential backoff, and deduplicated `visibilitychange`/`pageshow` wakes; bumped Service Worker to `agy-mobile-shell-v12.18` (16/16 backend tests passing).

## [v1.4.0] - 2026-12-05

### Highlights & Upgrades
- **Full Bilingual Chinese / English App (`web/src/lib/i18n.tsx`)**:
  - Auto-detects device/browser language on first visit (`auto` mode listening to system language changes) and persists manual choices cleanly in `localStorage`, synchronizing `<html lang>` and document title automatically.
  - Added an iOS 27 Liquid Glass one-tap **`EN` / `中`** button directly on the **Home header** (plus **Pairing** and **Face ID Lock** screens) for instant 0ms switching with **zero SSE reconnects and zero layout overflow** on `390px` viewports, alongside an **`Auto / 中文 / EN`** 3-way selector inside the Home status drawer.
  - Localized all 15 UI components, relative time labels, Markdown code/doc copy chips, approval modal tool & risk reasons, skill scope badges, English singular/plural grammar, and bilingual Dynamic Island toast tone detection.
- **80× Faster Home Sync & Zero Lock Contention (`server/app/main.py`, `desktop_bridge.py`, `web/src/App.tsx`)**:
  - Replaced the blocking 15-second 200–300 item desktop LS poll (`21.6–40s` under lock contention) with a decoupled **two-tier sync architecture**: foreground refresh runs a single-flight coalesced `quick_sync()` (`page_size=20, max_pages=1, include_archived=True`, `4.5s` timeout cap) in **`~230–270 ms`**, while deep historical alignment runs quietly in the background on startup and every 5 minutes without ever blocking foreground requests.
  - Added a 10-second `check_ls_status()` cache auto-warmed by any successful desktop RPC, eliminated the parallel refresh race between Projects & Recent views (`refresh=true` single-flight deduplication), and bumped Service Worker to `agy-mobile-shell-v12.12`.
- **VPN / Clash TUN `Error 1033` Permanent Bypass Guides (`docs/永久固定域名配置指南.md`, `docs/permanent-domain-guide.md`)**:
  - Documented the root cause of Cloudflare Tunnel `Error 1033` under Clash Verge / Mihomo / Surge TUN Fake-IP mode and provided ready-to-paste `fake-ip-filter` + `DIRECT` bypass rules so switching VPN nodes or subscriptions never drops the tunnel.

## [v1.3.0] - 2026-12-03

### Highlights & UX Upgrades
- **Standalone Centered Chinese Permission Approval Modal (`ApprovalModal.tsx`)**: Completely decoupled from the notification bell drawer (`FloatingBubble.tsx`) — high-risk command requests pop directly in the center of the visible viewport (even above the open iOS keyboard while typing), clearly stating in Chinese which project is requesting what permission, and disappear automatically upon tapping Allow/Deny without interrupting typing.
- **High-Density Title-Only Home List & 3-State Indicators (`HomeView.tsx`)**:
  - Removed noisy project count badges and multi-line conversation summaries/metric clutter, fitting nearly 2× more projects and conversations on screen (`44px` tap targets preserved).
  - Unified clear 3-state indicators across all sections: **blue spinning loader** (running), **emerald green dot** (newly finished & unread, red dot on error), and **clean/no icon** (read & idle).
- **120fps Inertia Right-Swipe Back & Preserved Scroll Position (`ChatView.tsx`, `App.tsx`)**:
  - Replaced CSS transition handoffs and 120Hz React re-renders with a pre-promoted GPU layer, non-passive `touchmove` scroll lock (`0–72px` trigger zone), and continuous `requestAnimationFrame` velocity-matched inertia glide — zero finger-release stutter.
  - Kept `HomeView` in an isolated `z-0` base layer preserving exact pixel scroll offset, collapsed/expanded states, and search text when returning from a chat, while newly finished tasks automatically jump to #1.
- **Desktop ↔ Mobile Unread & Archive Sync (`notify_activity.py`, `main.py`, `events.py`)**:
  - Added lightweight `PreInvocation` plugin hook (`/api/hooks/activity`, `<5ms`): continuing a conversation on Mac immediately clears mobile bell unread alerts & Home green dots and flips the row to spinning in real time via SSE `conversation_state`.
  - Filtered out phantom background subagent (`parent_conversation_id`) `Stop` notifications (plus automatic startup cleanup) and added double-guaranteed read-clearing on `GET /api/conversations/{id}/steps`.
  - Fixed `full_sync` to query `include_archived=True` and synced `expandedAllByProject` on mobile archive for 100% 1:1 desktop archive parity.
- **20×–36× Faster Chat Loading & Instant New Chat (`main.py`, `desktop_bridge.py`, `ChatView.tsx`, `NewChatSheet.tsx`)**:
  - Added SSE-safe `NonSSEGZipMiddleware` (compresses JSON/static responses >500B while strictly bypassing `/stream` SSE routes), capped `GetConversation` inside `GET /steps` at `450ms`, added `os.stat()` fast-path in SSE loops to eliminate idle JSONL disk re-parsing, and set Uvicorn `timeout_graceful_shutdown=2`.
  - Cold chat opens now fetch the latest 60 steps first (`18–35 KB` gzipped vs `668–759 KB` raw) with an on-demand **「加载更早记录」** pill and lazy-loaded `/api/skills`.
  - Removed blocking `refreshHomeData(true)` after creating a new conversation — new tasks now open immediately (`0ms` wait) with seeded initial prompt bubbles.
- **iPhone Photo Library Video Upload & Scrollable `/` Skills & Zero-Kill PWA Updates (`attachments.py`, `sw.js`)**:
  - Expanded native iPhone Photo Library picker to `accept="image/*,video/*"`, raised upload limit to `100 MB` (supporting `.mp4/.mov/.m4v/.webm/.mkv/.3gp`), and added automatic `ffmpeg` first-frame video thumbnails & video badges.
  - Upgraded inline `/` skill autocomplete to a touch-scrollable list (up to 60 matching skills) without iOS `pointerdown` scroll blocking.
  - Switched Service Worker (`agy-mobile-shell-v12.10`) navigation to Network-First + strict server `Cache-Control: no-store` headers + cache-busting `location.replace` reload so one-tap updates take effect immediately without swipe-killing the PWA.

## [v1.2.0] - 2026-12-03

### Native iOS Gestures & Micro-Interaction Polish
- **Pinch-to-Zoom & Drag-to-Dismiss Image Lightbox (`ImageLightbox.tsx`)**: Fullscreen attachment viewer supporting midpoint two-finger zoom (`0.62×`–`4.5×` with rubber-band spring back below `1×`), double-tap `1× ↔ 2.2×` zoom, pan while zoomed, single-finger downward drag-to-dismiss with dynamic backdrop fade/scale shrink, and `Esc` close.
- **Two-Stage Swipe Actions & Layout Animation (`SwipeableRow.tsx`)**: Native iOS left-swipe gestures across all Home conversation rows (Pinned/Starred, Project-grouped, and Recent views) — light swipe reveals **Pin / Archive**, full swipe past threshold arms full-width red **"松手归档"** with haptic feedback, plus single-open-row locking and Framer Motion `layout="position"` spring reflow.
- **Rubber-Band Pull-to-Refresh**: Damped top pull-to-refresh gesture on the Home conversation list with Liquid Glass status pill and smooth spring rebound.
- **Dynamic Island Status Capsule (`DynamicIslandToast.tsx`)**: Elastic dark top pill centered below `safe-top` (never obstructing the top-right notification bell) with semantic success/error/warning/sync icons and instant reconnect toast feedback.
- **Half / Full Two-Detent Bottom Sheets**: Upgraded **DocViewerSheet**, **SkillPickerSheet**, **FilesSheet**, and **NewChatSheet** to support drag-up full-screen expansion, drag-down half-screen snap, quick-flick dismiss, and one-tap handle detent toggle.
- **Cold-Load Shimmer Skeletons & SW `v12.2`**: Added diagonal shimmer `.agy-skeleton` placeholders (strictly on IndexedDB cache miss, honoring `prefers-reduced-motion`) for both Home and Chat views, and bumped Service Worker shell cache to `agy-mobile-shell-v12.2`.

## [v1.1.0] - 2026-12-03

### New Features
- **Native iOS Left-Edge Right-Swipe Back**: Edge gesture (`0–28px` from left screen edge) in `ChatView` with real-time follow translation and velocity threshold, cleanly isolated from code/table horizontal scrolling.
- **AI `.md` Document & Code Block One-Tap Copy + Liquid Glass Reader**:
  - Local `file://` Markdown/text links in AI replies now render as interactive chips with inline **Copy (`复制`)** and tap-to-read **Liquid Glass Document Viewer** (formatted Markdown / raw source toggle + one-tap copy full text).
  - Every fenced code block gets a language header with an independent **Copy** button.
  - Modified files in **FilesSheet** support online preview & one-tap copy, backed by a strictly sandboxed `GET /api/files/content` endpoint (blocks `.env`, keys, DBs, and out-of-scope paths).
- **Zero-Latency iPhone Face ID App Lock (WebAuthn)**:
  - Native iOS Face ID / Touch ID biometric lock (`authenticatorAttachment: "platform"`, `userVerification: "required"`, `transports: ["internal"]`).
  - Cached local `credential_id` + Secure Enclave UV-bit check delivers instant 0ms network-free Face ID popup on cold start or after `15s` background grace (preventing false locks during iOS Photo/File pickers), with Mac 6-digit PIN emergency unlock fallback.
- **Native iPhone Lock-Screen Push Notifications (Web Push / APNs)**:
  - Zero-third-party VAPID keypair auto-generated locally (`server/data/webpush.json`, `0600`, gitignored).
  - Sends real Apple APNs banner/lock-screen alerts on `Stop` (task completion/error) and `PreToolUse` (high-risk command approval), with tap-to-jump directly to the target conversation even when the PWA is closed.
- **Invoke Desktop Antigravity Skills from Mobile**:
  - New `GET /api/skills` endpoint automatically discovers project workspace (`.agents/skills`), user global (`~/.gemini/config/skills`), enabled plugin, and built-in skills.
  - Dual mobile triggers: type `/` in the composer for instant fuzzy autocomplete, or tap the **Skills (`技能`)** button in Chat & New Task sheets to browse grouped desktop skills.

## [v1.0.0] - 2026-12-03

### Highlights
- **iOS 27 Liquid Glass PWA (`web/`)**: Full Apple daylight Liquid Glass UI built with React 19, Vite 6, Tailwind v4, and Framer Motion — translucent detached header pills, floating composer island, `visualViewport` real-time keyboard tracking, `16px` zoom-free inputs, `44px` minimum tap targets, and `impeccable detect` 0 anti-patterns.
- **Native iPhone Photo Library + Files Dual Picker**: Dedicated **Photo (`相册`)** button (`accept="image/*"`) that opens the native iOS Photos/Camera picker directly, paired with a dedicated **File (`文件`)** button for documents/code/archives, plus zero-dependency macOS `sips` HEIC/HEIF thumbnail generation and automatic client-side image compression for fast 5G uploads.
- **Desktop-Parity Project Hub & Live Control (`server/`)**: FastAPI + SQLite WAL incremental indexer mirroring Antigravity Desktop's project-grouped list (latest 3 per project, expand more, pin/star/rename/archive, 20+ live models switcher, `<0.3s` IndexedDB offline resume, per-project `.mobile-inbox/` multimodal attachment routing).
- **Wi-Fi ↔ 5G Seamless Auto-Heal**: Dual SSE streams with explicit 10s `ping` heartbeats, 19s watchdog, automatic transient retry, instant SSE teardown when backgrounded (`0` mobile background battery drain), and Cloudflare HTTP/2 tunnel auto-healing (works out of the box with free `trycloudflare.com` quick tunnels, optionally upgrades to permanent Named Tunnels via `server/data/tunnel.env`).
- **Official-Spec Antigravity Plugin (`plugin/`)**: Zero `always_on` rules, Sidecar auto-launch with desktop, `Stop` hook pushing unread completion alerts to the mobile top-bar bell, `PreToolUse` high-risk command remote approval (`<2ms` silent fallback to desktop when phone is offline), Desktop C3 light-blue pill echo with automatic mobile deduplication, and `/mobile-remote` ops skill.
- **One-Click Mac Installer & Release Builder**: Cross-architecture `install.sh` (Apple Silicon & Intel, spaced-path safe) and `scripts/build_release.py` producing pre-built UTF-8 release zips.
