<p align="right">
  <b>简体中文</b> | <a href="./README_EN.md">English</a>
</p>

<div align="center">
  <img src="./web/public/icon-512.png" width="96" height="96" alt="Antigravity 手机端遥控台" />
  <h1>Antigravity 手机端遥控台</h1>
  <p><b>用 iPhone 随时随地（Wi-Fi / 5G 免代理直连）原生级掌控你 Mac 上的 Google Antigravity 桌面端</b></p>
  <p><i>苹果 iOS 27 液态玻璃 PWA · 原生相册与文件双选投喂 · 高危命令手机远程审批 · 官方规范插件闭环</i></p>

  <p>
    <a href="https://github.com/shixiaohouya/antigravity-mobile-remote/releases/tag/v1.0.0"><img src="https://img.shields.io/badge/版本-v1.0.0-0071E3?style=flat-square" alt="版本 v1.0.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/协议-MIT-1F9D45?style=flat-square" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/平台-macOS%20%2B%20iOS-1D1D1F?style=flat-square&logo=apple&logoColor=white" alt="macOS + iOS" />
    <img src="https://img.shields.io/badge/5G%20穿透-Cloudflare%20HTTP%2F2-F38020?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare HTTP/2" />
    <a href="#-赞赏与支持"><img src="https://img.shields.io/badge/赞赏-请作者喝咖啡-FF5E5B?style=flat-square&logo=wechat&logoColor=white" alt="赞赏支持" /></a>
  </p>
</div>

<p align="center">
  <img src="./docs/assets/hero-showcase.png" width="100%" alt="Antigravity 手机端遥控台 — iOS 27 液态玻璃真机展示" />
</p>

---

## ✨ 为什么做这个项目？

当 Agent 在电脑上跑长任务、写大工程或改论文时，你不必一直守在屏幕前。**Antigravity 手机端遥控台**把你 Mac 上的本地 Antigravity 变成随身私有控制台——离开工位后用 iPhone 5G 免代理随时看进度、直接从相册选截图投喂给对应项目、一键放行或拦截高危命令，**全链路直连自家 Mac，零三方云端中转、零封号风险**。

| 核心能力 | 实打实的体验细节 |
|---|---|
| **iOS 27 液态玻璃原生 PWA** | React 19 + Tailwind v4 + Framer Motion 精雕：通透冰雾蓝白画布、独立悬浮磨砂顶栏胶囊与悬空输入岛、`visualViewport` 键盘弹起零延迟跟随、`16px` 禁缩放、`44px` 触控热区，`impeccable detect` 0 违例。 |
| **原生相册 + 文件双选投喂** | 独立 **相册** 入口（纯 `accept="image/*"` 直呼 iPhone 系统相册与拍照）+ 独立 **文件** 入口（PDF/Office/代码/压缩包），内置 macOS `sips` HEIC 零依赖缩略图与 5G 端侧智能压图，附件自动归档到对应项目 `.mobile-inbox/`。 |
| **桌面同款项目竖排列表** | 与 Antigravity 桌面端完全一致的「按项目 / 按时间」双视图：默认每项目最近 3 条、展开更多、置顶/星标/重命名/归档、20+ 实时模型下拉切换、IndexedDB 离线镜像 `<0.3s` 切回秒显、实时查看代码改动 Diff 与上下文占比。 |
| **Wi-Fi ↔ 5G 无感切网自愈** | 开箱即用免费 Cloudflare HTTP/2 5G 穿透（可按需升级个人永久固定域名）；双 SSE 10s `ping` 心跳 + 19s 看门狗 + 瞬断自动重试；切去其他 App 瞬间断开长连接，手机后台 **0 耗电**。 |
| **桌面联动与高危命令审批** | 标准 Antigravity Plugin（0 字节 `always_on` 规则）：Sidecar 随桌面端自动启停；手机指令在桌面端自动生成 **C3 轻雾蓝胶囊回显** 且手机端自动去重；`Stop` 钩子实时推顶栏未读铃铛；`PreToolUse` 拦截 `rm -rf`/`sudo`/`git push` 推送手机放行（未连手机 `<2ms` 无感回落桌面端）。 |
| **100% 本机私有安全** | 256-bit HMAC 设备配对凭证、10 分钟过期 6 位 PIN 码与扫码绑定、一键吊销全部设备、本地回环强制 `NO_PROXY` 防系统代理劫持，所有数据永不离开你的 Mac。 |

<p align="center">
  <img src="./docs/assets/feature-screens.png" width="100%" alt="新建任务抽屉、按时间流、桌面端 C3 胶囊回显与高危命令远程审批" />
</p>

---

## 🧭 系统架构

```mermaid
flowchart LR
    subgraph iPhone["📱 iPhone Safari / 添加到主屏幕 PWA"]
        UI["iOS 27 液态玻璃界面\n(IndexedDB 离线镜像 + Service Worker)"]
    end

    subgraph Tunnel["🌐 免代理双网直连"]
        CF["Cloudflare HTTP/2 穿透隧道\n(默认免费临时通道 / 可选永久域名)"]
        LAN["局域网 Bonjour (.local:8789)"]
    end

    subgraph Mac["💻 你的 Mac（100% 本地私有）"]
        GW["FastAPI 控制与索引网关\n(0.0.0.0:8789 + SQLite WAL)"]
        PLUG["Antigravity 标准插件\n(Sidecar + Stop / PreToolUse Hooks)"]
        AGY["Google Antigravity 桌面端\n(ConversationService + agentapi)"]
    end

    UI <-->|"5G / Wi-Fi HTTPS + SSE"| CF
    UI <-->|"在家局域网"| LAN
    CF <-->|"127.0.0.1:8789"| GW
    LAN <--> GW
    GW <-->|"NO_PROXY 本地回环"| AGY
    AGY -->|"任务完成 / 高危拦截"| PLUG
    PLUG -->|"通知与审批回调"| GW
```

---

## 🚀 2 分钟极速上手

### 环境要求
- **macOS**（Apple Silicon M 系列 / Intel 均兼容）并已安装 **Google Antigravity 桌面端**
- **Python 3.10+**（若缺失可执行 `brew install python`）
- **cloudflared**（用于 5G 外网免代理穿透，`brew install cloudflared`；纯局域网使用可不装）
- **iPhone**（Safari 打开配对后点「分享 → 添加到主屏幕」即可获全屏原生体验）

### 方式一（最省心推荐）：下载预编译 Release 包 + 发一段话给 Antigravity 自动装

1. 前往 [**Releases 最新版**](https://github.com/shixiaohouya/antigravity-mobile-remote/releases/latest) 下载 **`Antigravity-Mobile-Remote-v1.0.0.zip`**（已内置编译好的 `web/dist/`，**免装 Node.js / pnpm**）。
2. 解压到你 Mac 上一个不会乱删的常驻目录（如 `~/Applications/Antigravity-Mobile-Remote`），**用 Antigravity 打开该文件夹**，直接把下面这段话发给它：

```text
请帮我把当前目录里的「Antigravity 手机端遥控台」部署到我的 Mac 上：
1. 先检查本机环境：python3（需 3.10+）和 cloudflared（若缺 cloudflared 请用 brew install cloudflared 安装；没有 Homebrew 就先告知我用局域网模式）；
2. 运行 ./install.sh（自动创建 server/.venv 装依赖、将本机绝对路径写入 plugin/ 的 Sidecar/Hooks/Skill、软链挂载插件到 ~/.gemini/config/plugins/antigravity-mobile-bridge 并跑 agy plugin validate --strict 校验）；
3. 运行后端自检：PYTHONPATH=./server ./server/.venv/bin/pytest -q server/tests/test_stage1.py 确认全部通过；
4. 启动 ./start_mobile_bridge.sh 验证 http://127.0.0.1:8789/api/health 正常，把生成的 5G 临时穿透网址、局域网地址、6 位配对 PIN 码和一键配对链接发给我，方便我用 iPhone Safari 打开配对并「添加到主屏幕」。
```

### 方式二：开发者源码克隆安装

```bash
git clone https://github.com/shixiaohouya/antigravity-mobile-remote.git
cd antigravity-mobile-remote
./install.sh --auto-brew
./start_mobile_bridge.sh
```

> **提示**：源码克隆模式需要本机安装 `pnpm`（或 `npm`），`./install.sh` 会自动编译 `web/dist/`。启动后用 iPhone 相机扫终端二维码完成绑定，再点 Safari 底部「分享 → 添加到主屏幕」即可。

---

## 🌐 进阶：升级永久固定域名（可选）

开箱默认走 Cloudflare 免费临时通道（`https://xxxx.trycloudflare.com`，零成本即可体验，重启 Mac 后网址会刷新）。如果你希望 iPhone 主屏幕永远固定一个专属网址（例如 `https://agy.yourdomain.com`，在家 Wi-Fi 与外出 5G 无感无缝切换），按 4 步文档升级即可：
- 完整教程：[docs/永久固定域名配置指南.md](./docs/永久固定域名配置指南.md)（可直接让你的 Antigravity 按文档带你一步步配好）

---

## 📁 目录结构

```text
antigravity-mobile-remote/
├── install.sh                    # 跨芯片一键安装与插件路径自动渲染脚本
├── start_mobile_bridge.sh        # 本地网关 (:8789) + Cloudflare HTTP/2 隧道自愈守护
├── server/                       # FastAPI 控制网关、SQLite WAL 增量索引、HMAC 鉴权与单测
├── web/                          # React 19 + Vite 6 + Tailwind v4 iOS 27 液态玻璃 PWA
├── plugin/                       # 标准 Antigravity 插件（Sidecar / Stop & PreToolUse Hooks / 技能）
├── scripts/build_release.py      # 自动化隐私审计与 UTF-8 发版打包脚本
└── docs/                         # 永久域名中英配置指南与展示视觉素材
```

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

## ☕ 赞赏与支持

如果 **Antigravity 手机端遥控台** 帮你省下了守在电脑前的时间，欢迎在右上角点亮一颗 **⭐️ Star**，也可以请作者喝杯咖啡支持持续打磨！

<div align="center">
  <table>
    <tr>
      <td align="center">
        <img src="./docs/assets/sponsor-wechat.png" width="220" alt="微信赞赏码" /><br />
        <sub><b>微信扫码赞赏 · 感谢支持</b></sub>
      </td>
    </tr>
  </table>
</div>

---

## 📄 开源协议

本项目基于 [MIT License](./LICENSE) 开源。
