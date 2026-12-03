<p align="right">
  <a href="./README.md">简体中文</a> | <b>English</b>
</p>

<div align="center">
  <img src="./web/public/icon-512.png" width="96" height="96" alt="Antigravity Mobile Remote" />
  <h1>Antigravity Mobile Remote</h1>
  <p><b>Control Google Antigravity Desktop from your iPhone — anywhere over Wi-Fi or 5G, with zero phone proxy.</b></p>
  <p><i>iOS 27 Liquid Glass PWA · APNs Lock-Screen Push · Instant Face ID Lock · Desktop Skills Invocation · One-Tap .md Copy</i></p>

  <p>
    <a href="https://github.com/shixiaohouya/antigravity-mobile-remote/releases/tag/v1.2.0"><img src="https://img.shields.io/badge/release-v1.2.0-0071E3?style=flat-square" alt="Release v1.2.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-1F9D45?style=flat-square" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/platform-macOS%20%2B%20iOS-1D1D1F?style=flat-square&logo=apple&logoColor=white" alt="macOS + iOS" />
    <img src="https://img.shields.io/badge/5G%20tunnel-Cloudflare%20HTTP%2F2-F38020?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare HTTP/2" />
    <a href="#-sponsor--support"><img src="https://img.shields.io/badge/sponsor-buy%20me%20a%20coffee-FF5E5B?style=flat-square&logo=wechat&logoColor=white" alt="Sponsor" /></a>
  </p>
</div>

<p align="center">
  <img src="./docs/assets/hero-showcase.png" width="100%" alt="Antigravity Mobile Remote — iOS 27 Liquid Glass UI Showcase" />
</p>

---

## ✨ Why Antigravity Mobile Remote?

Long agent runs shouldn't chain you to your desk. **Antigravity Mobile Remote** turns your Mac's local Antigravity Desktop into a private, zero-relay, iOS-native remote workbench — you leave your desk, review progress on 5G, attach screenshots straight from your iPhone Photo Library, approve high-risk shell commands with one tap, and never touch third-party clouds.

| Capability | What You Actually Get |
|---|---|
| **iOS 27 Liquid Glass PWA** | Built with React 19 + Tailwind v4 + Framer Motion: frosted detached top pills, floating composer dock, **left-edge swipe back, two-stage swipe actions (pin/archive), rubber-band pull-to-refresh, pinch-to-zoom & drag-to-dismiss lightbox, half/full two-detent bottom sheets, Dynamic Island status capsule, and shimmer skeletons**, `visualViewport` keyboard tracking, `16px` zoom-free inputs, and `44px` tap targets. |
| **Native Photo, File & Desktop Skills** | Dedicated **Photo** (`accept="image/*"`, native Photos/Camera + macOS `sips` HEIC thumbnails), **File** picker, and **Skills** launcher — auto-discovers workspace, global, plugin, and built-in Antigravity Skills with inline `/` autocomplete and grouped picker sheet. |
| **AI `.md` Docs & Code One-Tap Copy** | Local `file://` Markdown/text links (including Artifacts) render as interactive chips with inline **Copy** and a Liquid Glass reader (formatted/raw toggle); every code block and modified file supports one-tap copy. |
| **APNs Lock-Screen Push & Instant Face ID** | Native iOS 16.4+ **Web Push (Apple APNs via local VAPID, zero third-party relay)** delivers task completion & approval banners even when locked; **Face ID App Lock** via WebAuthn Secure Enclave pops up with 0ms network wait (+ 15s grace & Mac PIN fallback). |
| **Desktop-Parity Project Hub** | Mirrors Antigravity Desktop's project-grouped view (latest 3 per project, expand more, pin/star/rename/archive, 20+ live models switcher, `<0.3s` IndexedDB offline resume, and live file-diff inspection). |
| **Wi-Fi ↔ 5G Auto-Heal & Official Plugin** | Out-of-the-box Cloudflare HTTP/2 tunnel (free quick tunnel or permanent domain), 0 background drain, and official-spec Antigravity Plugin (`0` `always_on` rules) with Sidecar auto-start, Desktop C3 echo deduplication, and `PreToolUse` remote approval. |

<p align="center">
  <img src="./docs/assets/feature-screens.png" width="100%" alt="New Desktop Task, Chronological Stream, Desktop C3 Echo & Remote Approval" />
</p>

---

## 🧭 Architecture

```mermaid
flowchart LR
    subgraph iPhone["📱 iPhone Safari / Home Screen PWA"]
        UI["iOS 27 Liquid Glass UI\n(IndexedDB Offline Mirror + SW)"]
    end

    subgraph Tunnel["🌐 Zero-Proxy Direct Transport"]
        CF["Cloudflare HTTP/2 Tunnel\n(Free Quick Tunnel or Custom Domain)"]
        LAN["LAN Bonjour (.local:8789)"]
    end

    subgraph Mac["💻 Your Mac (100% Local)"]
        GW["FastAPI Control Gateway\n(0.0.0.0:8789 + SQLite WAL)"]
        PLUG["Antigravity Plugin\n(Sidecar + Stop / PreToolUse Hooks)"]
        AGY["Google Antigravity Desktop\n(ConversationService + agentapi)"]
    end

    UI <-->|"5G / Wi-Fi HTTPS + SSE"| CF
    UI <-->|"Home Wi-Fi"| LAN
    CF <-->|"127.0.0.1:8789"| GW
    LAN <--> GW
    GW <-->|"NO_PROXY Loopback"| AGY
    AGY -->|"Stop / PreToolUse"| PLUG
    PLUG -->|"Alerts & Approvals"| GW
```

---

## 🚀 Quick Start (2 Minutes)

### Prerequisites
- **macOS** (Apple Silicon or Intel) with **Google Antigravity Desktop** installed
- **Python 3.10+** (`brew install python` if needed)
- **cloudflared** for 5G remote access (`brew install cloudflared`; optional if LAN-only)
- **iPhone** with Safari (add to Home Screen for full-screen native experience)

### Option A · Easiest: Download Release ZIP + 1-Click Antigravity Prompt (No Node.js Needed)

1. Download **`Antigravity-Mobile-Remote-v1.2.0.zip`** from [**Releases**](https://github.com/shixiaohouya/antigravity-mobile-remote/releases/latest) (already includes pre-compiled `web/dist/`).
2. Unzip it into a permanent folder (e.g. `~/Applications/Antigravity-Mobile-Remote`), open that folder in **Antigravity**, and send:

```text
Please set up Antigravity Mobile Remote in the current folder for my Mac:
1. Check python3 (3.10+) and cloudflared (install via `brew install cloudflared` if missing);
2. Run `./install.sh` to create `server/.venv`, configure local paths in `plugin/`, symlink the plugin to `~/.gemini/config/plugins/antigravity-mobile-bridge`, and run `agy plugin validate --strict`;
3. Run `PYTHONPATH=./server ./server/.venv/bin/pytest -q server/tests/test_stage1.py` to verify backend health;
4. Start `./start_mobile_bridge.sh`, verify `http://127.0.0.1:8789/api/health`, and give me the 5G tunnel URL, LAN URL, 6-digit PIN, and QR pairing link for my iPhone.
```

### Option B · From Source (Developers)

```bash
git clone https://github.com/shixiaohouya/antigravity-mobile-remote.git
cd antigravity-mobile-remote
./install.sh --auto-brew
./start_mobile_bridge.sh
```

> **Note:** Cloning from source requires `pnpm` (or `npm`) so `./install.sh` can build `web/dist/`. Once running, scan the terminal QR code with your iPhone Camera, then tap Safari **Share → Add to Home Screen**.

---

## 🌐 Optional: Upgrade to a Permanent Custom Domain

Out of the box, `./start_mobile_bridge.sh` launches a free `trycloudflare.com` quick tunnel (URL rotates after Mac reboots). If you want **one permanent iPhone Home Screen icon forever** (e.g. `https://agy.yourdomain.com`) with seamless Wi-Fi ↔ 5G handoff, follow the 4-step guide:
- English: [docs/permanent-domain-guide.md](./docs/permanent-domain-guide.md)
- 简体中文：[docs/永久固定域名配置指南.md](./docs/永久固定域名配置指南.md)

---

## 📁 Project Layout

```text
antigravity-mobile-remote/
├── install.sh                    # Cross-architecture macOS setup & plugin installer
├── start_mobile_bridge.sh        # Gateway (:8789) + Cloudflare HTTP/2 tunnel watchdog
├── server/                       # FastAPI gateway, SQLite WAL indexer, HMAC auth & pytest suite
├── web/                          # React 19 + Vite 6 + Tailwind v4 iOS 27 Liquid Glass PWA
├── plugin/                       # Official-spec Antigravity Plugin (Sidecar, Hooks, /mobile-remote skill)
├── scripts/build_release.py      # Privacy-audited UTF-8 release packager
└── docs/                         # Custom domain guides & visual showcase assets
```

---

## 🗺️ Roadmap

Feature requests and votes are welcome in [Issues](https://github.com/shixiaohouya/antigravity-mobile-remote/issues):

- [x] **`v1.0.0`**: iOS 27 Liquid Glass PWA, desktop-parity project hub, native Photo & File dual picker, Wi-Fi ↔ 5G seamless auto-heal, and official-spec Antigravity Plugin
- [x] **`v1.1.0`**: Native left-edge swipe back, AI `.md` doc & code-block one-tap copy + Liquid Glass reader, zero-latency Face ID lock, Apple APNs lock-screen push notifications, and desktop Skills invocation
- [x] **`v1.2.0` · Native iOS Gesture & Micro-Interaction Polish**: Two-stage swipe actions on conversation rows (pin/archive), pinch-to-zoom & drag-to-dismiss fullscreen image viewer, multi-detent half/full bottom sheets, rubber-band pull-to-refresh, Dynamic Island status capsule, and shimmer skeletons
- [ ] **`v2.0.0` · Multi-Agent Remote Control**: Auto-detect locally installed CLIs to optionally control **Claude Code** (`--resume` streaming + native Hooks push/approval + Claude Skills) and **Codex CLI** (`codex exec resume` streaming) from the same iPhone PWA

---

## 📈 Star History

<a href="https://star-history.com/#shixiaohouya/antigravity-mobile-remote&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=shixiaohouya/antigravity-mobile-remote&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=shixiaohouya/antigravity-mobile-remote&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=shixiaohouya/antigravity-mobile-remote&type=Date" width="100%" />
  </picture>
</a>

---

## ☕ Sponsor & Support

If **Antigravity Mobile Remote** makes your Mac + iPhone workflow smoother, consider giving it a **⭐️ Star** or buying the author a coffee via WeChat Pay — every bit of support keeps the project polished and maintained!

<div align="center">
  <table>
    <tr>
      <td align="center">
        <img src="./docs/assets/sponsor-wechat.png" width="220" alt="WeChat Pay Sponsor" /><br />
        <sub><b>WeChat Pay · 微信赞赏支持</b></sub>
      </td>
    </tr>
  </table>
</div>

---

## 📄 License

Released under the [MIT License](./LICENSE).
