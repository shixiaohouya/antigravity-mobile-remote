# Changelog

All notable changes to **Antigravity Mobile Remote** are documented in this file.

## [v1.0.0] - 2026-12-03

### Highlights
- **iOS 27 Liquid Glass PWA (`web/`)**: Full Apple daylight Liquid Glass UI built with React 19, Vite 6, Tailwind v4, and Framer Motion — translucent detached header pills, floating composer island, `visualViewport` real-time keyboard tracking, `16px` zoom-free inputs, `44px` minimum tap targets, and `impeccable detect` 0 anti-patterns.
- **Native iPhone Photo Library + Files Dual Picker**: Dedicated **Photo (`相册`)** button (`accept="image/*"`) that opens the native iOS Photos/Camera picker directly, paired with a dedicated **File (`文件`)** button for documents/code/archives, plus zero-dependency macOS `sips` HEIC/HEIF thumbnail generation and automatic client-side image compression for fast 5G uploads.
- **Desktop-Parity Project Hub & Live Control (`server/`)**: FastAPI + SQLite WAL incremental indexer mirroring Antigravity Desktop's project-grouped list (latest 3 per project, expand more, pin/star/rename/archive, 20+ live models switcher, `<0.3s` IndexedDB offline resume, per-project `.mobile-inbox/` multimodal attachment routing).
- **Wi-Fi ↔ 5G Seamless Auto-Heal**: Dual SSE streams with explicit 10s `ping` heartbeats, 19s watchdog, automatic transient retry, instant SSE teardown when backgrounded (`0` mobile background battery drain), and Cloudflare HTTP/2 tunnel auto-healing (works out of the box with free `trycloudflare.com` quick tunnels, optionally upgrades to permanent Named Tunnels via `server/data/tunnel.env`).
- **Official-Spec Antigravity Plugin (`plugin/`)**: Zero `always_on` rules, Sidecar auto-launch with desktop, `Stop` hook pushing unread completion alerts to the mobile top-bar bell, `PreToolUse` high-risk command remote approval (`<2ms` silent fallback to desktop when phone is offline), Desktop C3 light-blue pill echo with automatic mobile deduplication, and `/mobile-remote` ops skill.
- **One-Click Mac Installer & Release Builder**: Cross-architecture `install.sh` (Apple Silicon & Intel, spaced-path safe) and `scripts/build_release.py` producing pre-built UTF-8 release zips.
