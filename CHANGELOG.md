# Changelog

All notable changes to **Antigravity Mobile Remote** are documented in this file.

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
