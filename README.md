<p align="right">
  <b>简体中文</b> | <a href="./README_EN.md">English</a>
</p>

<div align="center">
  <img src="./web/public/icon-512.png" width="96" height="96" alt="Antigravity 手机端遥控台" />
  <h1>Antigravity 手机端遥控台</h1>
  <p><b>用 iPhone / Android 随时随地（Wi-Fi / 5G 免代理直连）原生级掌控你 Mac 上的 Google Antigravity 桌面端</b></p>
  <p><i>苹果 iOS 27 液态玻璃 PWA · iOS &amp; Android 双端适配 · 锁屏系统推送 · 生物识别应用锁 · 电脑 Skill 随手调用</i></p>

  <p>
    <a href="https://github.com/shixiaohouya/antigravity-mobile-remote/releases/tag/v2.0.0"><img src="https://img.shields.io/badge/版本-v2.0.0-0071E3?style=flat-square" alt="版本 v2.0.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/协议-MIT-1F9D45?style=flat-square" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/平台-macOS%20%2B%20iOS%20%2B%20Android-1D1D1F?style=flat-square&logo=apple&logoColor=white" alt="macOS + iOS + Android" />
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
| **iOS + Android 液态玻璃原生 PWA** | React 19 + Tailwind v4 + Framer Motion 精雕，全量静态资源预压缩为 Brotli（12 份产物 `773.47 KB -> 192.38 KB`，主入口 `53.70 KB` br），配合 7 个二级抽屉按需懒加载、分片自愈边界与 SW `v12.27` 持久资源缓存：原创 **iOS 27 液态玻璃小鳐图标**、**Android 系统返回键/侧滑逐层历史栈 + Chrome 一键安装到主屏幕 + 低端 GPU 轻量模糊档**、**一轮一卡回复合并与三层按需步骤折叠**、**`React.memo` 渲染隔离加 `content-visibility` 虚拟化**、**120fps 惯性右滑返回 / 两段左滑置顶归档 / 多图左右滑灯箱 / 独立居中中文审批窗**，以及一键引用、会话内极速检索、常用指令、双保险红色停止按钮与带原附件零流量重编。 |
| **零臃肿全模态预览 + 5G 视频秒播** | 懒加载液态玻璃预览抽屉（仅 `6.03 KB` gzip，零新增三方重库）：AI 回复底部自动去重展示 **4:3 图片/视频液态玻璃缩略图画廊**；支持 **Apple Silicon 硬件加速 540p 2 秒低码 HLS 边转边播**（354 MB 原片约 0.6s 出首段、总流量缩减 55×，支持原画/流畅切换与关闭秒断后台下载）、Mac 端按页渲染 **PDF**（支持左右滑翻页放大）、临时票据沙箱 **HTML 交互页**、HEIC 图片、`.docx`/`.xlsx`/`.zip` 原生下载卡片及 `.md`/代码块一键复制；完整兼容新版 `gitFolder` 项目目录与超长截断日志全量鉴权。 |
| **对话内实时换模型 + 子代理实时看板** | 极简底栏将相册（图片+100MB视频）/文件/技能收拢进 **`+` 聚合菜单**，并列**对话内实时切模型胶囊**（单条消息即刻切换模型，无需开新会话）与圆形上下文占比环；顶栏与运行卡实时透出**活跃子代理数量与嵌套进度卡片**，同时彻底隔离 `run_workflow` 子代理不污染主列表。 |
| **锁屏系统通知 + 0.5s 跨端已读同步 + Face ID** | 接入 iOS 16.4+ 原生 **Web Push（直走苹果 APNs，零三方中转）**，自动过滤子智能体幽灵通知；**电脑端点击查看未读会话（即使不发新消息）0.5 秒内通过只读监听 + SSE 自动消掉手机端红点与绿点**；内置 WebAuthn **Face ID 生物锁**（本机安全隔区 0ms 瞬时唤起 + 15 秒切出宽限 + Mac 6 位 PIN 兜底）。 |
| **高密度三态项目列表 + 中英双语切换** | 与桌面端 1:1 同步归档的纯标题高密度列表（**蓝色转圈运行中 / 翠绿圆点运行完未读 / 任务完成自动排第一**）；**内置完整中英双语界面**（首次访问自动匹配手机系统语言，首页顶栏提供 `EN` / `中` 胶囊一键无刷切换，展开状态卡支持 `自动 / 中文 / EN`）；防 SSE 缓冲 GZip + 首屏 60 步极速加载 + 新建秒进 + IndexedDB `<0.3s` 切回秒开。 |
| **全栈极速引擎与 `kqueue` 实时推送** | 后端内置 `os.pread` 增量日志续读引擎 + `orjson` 解析 + 持久化 SQLite WAL 连接池与差异写入；macOS 原生 `kqueue` 监听替代高频空扫，多端共享单路 SSE 广播，100 并发订阅分发延迟约 `2.11 ms`；首屏聚合 `/api/bootstrap` 搭配 ETag `304` 校验，思考过程按需懒加载，`Settings` 目录隔离护栏、瞬时 LS 超时防误扫护栏与 `PRAGMA data_version` 外部改库自愈，39 项后端回归测试全绿。 |
| **Wi-Fi ↔ 5G 自愈与官方插件闭环** | 开箱即用免费 Cloudflare HTTP/2 5G 穿透与免划掉热更新，硬刷新保留不变哈希库包复用近 70% 首屏体积；标准 Antigravity Plugin 零 `always_on` 规则，内置 `.bridge_alive` / `.stop_active` 哨兵极速放行与原生 socket 回环回调。 |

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
- **iPhone / Android 手机**：iOS 用 Safari 点“分享 → 添加到主屏幕”，Android 用 Chrome / Edge 打开后点状态抽屉内“安装到主屏幕”或浏览器菜单“安装应用”即可全屏运行；Android 锁屏 Web Push 依赖 Google FCM 通道，国内免代理环境仍完整支持前台通知与顶栏未读铃铛。

### 方式一（最省心推荐）：下载预编译 Release 包 + 发一段话给 Antigravity 自动装

1. 前往 [**Releases 最新版**](https://github.com/shixiaohouya/antigravity-mobile-remote/releases/latest) 下载 **`Antigravity-Mobile-Remote-v2.0.0.zip`**（已内置编译好的 `web/dist/`，**免装 Node.js / pnpm**）。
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
- 完整教程（含 Clash Verge / Mihomo TUN 模式防 `Error 1033` 永久放行配置）：[docs/永久固定域名配置指南.md](./docs/永久固定域名配置指南.md)（可直接让你的 Antigravity 按文档带你一步步配好）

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

## 🗺️ 路线图（Roadmap）

欢迎在 [Issues](https://github.com/shixiaohouya/antigravity-mobile-remote/issues) 提出建议或为最想要的功能投票：

- [x] **`v1.0.0`**：iOS 27 液态玻璃 PWA、桌面同款项目竖排列表、相册/文件原生双选、Wi-Fi ↔ 5G 自动重连与官方规范插件闭环
- [x] **`v1.1.0`**：左边缘右滑返回、AI `.md` 文档与代码块一键复制 + 在线阅读器、零延迟 Face ID 应用锁、苹果 APNs 锁屏系统推送、手机端 `/` 呼出电脑全部 Skill
- [x] **`v1.2.0` · iOS 原生手感与微交互精雕**：会话列表两段左滑置顶/归档、附件大图双指缩放与单指下滑关闭、底部抽屉半屏/全屏双档停靠、下拉阻尼刷新、灵动岛风格动态状态胶囊与冷载扫光骨架屏
- [x] **`v1.3.0` · 极致流畅与全链路同步升级**：独立居中中文权限审批窗（与铃铛解耦）、首页三态高密度纯标题列表、120fps rAF 惯性右滑（零松手卡顿且保持原滚动位置）、防 SSE 缓冲 GZip + 首屏 60 步 20× 极速加载、新建对话秒进、iPhone 相册 100MB 视频上传 + 首帧缩略图、`/` 技能可滑动选择、`PreInvocation` 电脑续聊消未读、子智能体防误报、归档与桌面端 1:1 同步及免划掉一键热更新
- [x] **`v1.4.0` · 全站中英双语版 + 80× 极速刷新**：全站 15 个组件原生中英双语（自动识别手机系统语言 + 首页顶栏 `EN` / `中` 胶囊 0 延迟无重连切换 + 状态卡“自动 / 中文 / EN”三档）、快扫/深扫分层解耦与单飞去重（后端同步从 `21.6～40s` 压至 `0.27s`）+ 10 秒 LS 状态缓存、补齐中英版 VPN / Clash TUN 模式防 `Error 1033` 永久放行教程
- [x] **`v1.5.0` · 全模态预览秒播、对话内换模型、子代理看板与无感切网加固**：新增懒加载全模态预览（图片/HEIC、Mac 按页渲染 PDF、临时票据沙箱 HTML、Apple 硬件 540p/24fps 低码 2s HLS 边转边播 + 首帧防偷跑原画与关闭灭杀僵尸流）、AI 回复底部 4:3 液态玻璃双列媒体画廊、对话内实时切换模型 + 活跃子代理嵌套卡片 + 极简 `+` 聚合输入栏、根治 `run_workflow` 子代理泄露、以及 `uvicorn 120s Keep-Alive` + 挂钟 8s 心跳 + 2.8s 静默切网宽限 SSE 引擎
- [x] **`v1.6.0` · 极致流畅架构、高频微效率、0.5s 跨端已读同步与全新小鳐图标**：抽离 `React.memo` 对话轮次与 `content-visibility` 长对话虚拟化（秒表跳动零全树重绘）、Vite 拆包主入口瘦身 3.2×（`198 KB / 56.2 KB gzip`）+ 7 个二级抽屉懒加载 + SW 持久化资源缓存、首页按下瞬时预取（`mark_read=false` 防滑动误消未读）、一键引用 AI 回复 / 对话内关键词极速跳转 / `+` 菜单可管理常用指令胶囊、桌面端点击查阅 0.5 秒自动同步消手机未读（纯只读监听 `annotations/*.pbtxt` + SSE 实时广播），以及全新原创 iOS 27 液态玻璃 Q 弹小鳐全套图标
- [x] **`v1.7.0` · 双保险停止、带原附件重编、多图左右滑灯箱与 PDF/MD 根治修复**：重写 3 槽横向轮播多图灯箱（方向锁防误触 + 邻图预加载 + PDF 放大翻页）；新增手机端双保险红色停止按钮（底部发送键运行态自动切红 + 进度卡常驻停止胶囊 + `PreToolUse` 覆盖 6 类工具 `<2ms` 硬刹车）；新增已发消息“重新编辑 / 停止并重编”与待送达气泡“撤回重编”（`POST /api/attachments/reattach` 零流量复用原附件）；四层根治懒加载分片缓存投毒（缺失 `/assets/*` 返回 `404` + SW `v12.23 / assets-v2` 防缓存 HTML + `lazyWithChunkRetry` 自愈边界 + `.docx`/`.xlsx`/`.zip` 下载卡片）；彻底修复新版 `gitFolder` 项目与截断长日志导致的 PDF / `.md` 误报 403（含 macOS APFS NFC/NFD 归一化）
- [x] **`v1.8.0` · 全栈性能引擎、一轮一卡极简步骤与热更新提速**：新增 `TranscriptTailEngine` 增量 `os.pread` 续读与 `orjson` 解析、macOS 原生 `kqueue` 文件监听与单生产者共享 SSE 广播、持久化 SQLite WAL 连接池加差异写入、`/api/bootstrap` 聚合首屏与弱 ETag `304` 校验、`ListConversations` `pageSize<=50` 避开延迟陡坡、哨兵快速放行与原生 socket 插件 Hook、构建期 Brotli/Gzip 预压缩将静态包从 `766.16 KB` 压至 `190.76 KB`；聊天页升级一轮一卡合并与三层按需步骤折叠，自动过滤内部状态噪音、按中文分类汇总工具、按需 4 路并发拉取思考过程并支持站内搜索自动展开；SW `v12.26` 精简安装预缓存且硬刷新保留不可变哈希库包，同时新增 `Settings` 路径隔离护栏与 `PRAGMA data_version` 外部改库自动自愈，后端回归测试扩至 38 项全通过
- [x] **`v1.9.0` · Android PWA 完整适配与同步自愈加固**：新增 LIFO 系统返回键与全面屏侧滑历史栈 `useBackHandler` 逐层关闭弹窗与聊天页，安卓端自动避让左边缘 `0–23 px` 系统手势且 iOS `0–72 px` 零退化；补齐 `interactive-widget=resizes-visual` 与 `window.resize` 软键盘视口联动、视频 HLS 运行期失败自动回退 540p 流畅 MP4、按平台自动切换默认设备名与指纹生物识别文案、状态抽屉优先显示局域网 IP、Chrome `beforeinstallprompt` 一键安装到主屏幕、低端安卓 GPU 轻量模糊档及 SW `v12.27`，经 Android 16 ARM64 Chrome 133 实机验证；同步纳入 LS 瞬时超时防误扫子代理护栏与 `deep_sync` 指数退避重试，后端回归测试达 39 项全通过
- [x] **`v2.0.0` · Codex 双工作台、交互式多选题弹窗与划词评论**：自动探测本机 **Codex CLI / Codex Desktop**，新增完全隔离的首页双工作台切换器（`Antigravity` / `Codex`，独立 IndexedDB 镜像与 ETag），只读 WAL 毫秒级同步全部 Codex 项目、会话、思考、命令、文件修改、子代理与精确上下文占比，通过官方 `codex app-server` JSON-RPC 支持新建/续聊/中途插话/打断/压缩/归档/原生图片发送、推理深度与审批策略切换；新增双引擎居中液态玻璃**交互式多选题弹窗**（Antigravity `ask_question` 零阻塞 Hook 与 Codex `requestUserInput`）以及对话流/文档预览**划词选中评论队列**，升级 SW `v12.30`，后端 46 项回归测试全绿
- [ ] **`v2.1.0` · Claude Code 工作台扩展**：按需扩展支持 **Claude Code**（`--resume` 流式续聊 + 原生 Hooks 推送审批 + Claude Skills），实现一台手机统管 Mac 全家桶 AI 编程助手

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
