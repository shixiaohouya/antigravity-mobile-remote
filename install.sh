#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${HOME}/.gemini/antigravity/bin:${PATH:-/usr/bin:/bin}"

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVER_DIR="$ROOT_DIR/server"
WEB_DIR="$ROOT_DIR/web"
PLUGIN_DIR="$ROOT_DIR/plugin"
SKIP_PLUGIN=0
AUTO_BREW=0

for arg in "$@"; do
  case "$arg" in
    --skip-plugin) SKIP_PLUGIN=1 ;;
    --auto-brew) AUTO_BREW=1 ;;
    -h|--help)
      echo "Usage: ./install.sh [--auto-brew] [--skip-plugin]"
      echo "  --auto-brew    Auto-install cloudflared via Homebrew if missing"
      echo "  --skip-plugin  Prepare Python env & local configs without symlinking plugin"
      exit 0
      ;;
  esac
done

echo "================================================================"
echo "Antigravity Mobile Remote (v1.3.0 · iOS 27 Liquid Glass) Setup"
echo "Directory: $ROOT_DIR"
echo "================================================================"

# 1. Locate Python 3.10+
pick_python() {
  local cand
  for cand in \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      local bin
      bin="$(command -v "$cand")"
      if "$bin" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        echo "$bin"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(pick_python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "[Error] Python 3.10+ not found. Please install: brew install python"
  exit 1
fi
echo "[1/6] Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

# 2. Prepare isolated backend venv
VENV_DIR="$SERVER_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  echo "[2/6] Creating isolated venv at server/.venv ..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
else
  echo "[2/6] Reusing existing server/.venv ..."
fi

echo "      Installing Python dependencies (server/requirements.txt)..."
"$VENV_PY" -m pip install --disable-pip-version-check -r "$SERVER_DIR/requirements.txt"

# 3. Ensure frontend bundle web/dist exists (pre-built in Release zips; auto-build on git clone)
if [[ -f "$WEB_DIR/dist/index.html" ]]; then
  echo "[3/6] Pre-built PWA bundle detected at web/dist/ (Node.js not required)."
else
  echo "[3/6] web/dist/ not found (source clone). Building frontend PWA..."
  if command -v pnpm >/dev/null 2>&1; then
    (cd "$WEB_DIR" && pnpm install --frozen-lockfile && pnpm build)
  elif command -v npm >/dev/null 2>&1; then
    (cd "$WEB_DIR" && npm install && npm run build)
  else
    echo "[Error] Neither pre-built web/dist/ nor pnpm/npm was found."
    echo "        Either install pnpm (brew install pnpm) or download the pre-built Release zip."
    exit 1
  fi
fi

# 4. Check cloudflared (for 5G remote tunnel)
if command -v cloudflared >/dev/null 2>&1; then
  echo "[4/6] cloudflared detected: $(command -v cloudflared)"
else
  if [[ "$AUTO_BREW" -eq 1 ]] && command -v brew >/dev/null 2>&1; then
    echo "[4/6] Installing cloudflared via Homebrew..."
    brew install cloudflared
  else
    echo "[4/6] cloudflared not found (LAN works immediately; run 'brew install cloudflared' for 5G)."
  fi
fi

# 5. Render machine-specific paths into plugin/ (compatible with Apple Silicon, Intel, and spaced paths)
echo "[5/6] Rendering local paths into plugin Sidecar / Hooks / Skill..."
"$VENV_PY" - "$ROOT_DIR" "$VENV_PY" "$HOME" <<'PYEOF'
import json
import os
import shlex
import sys
from pathlib import Path

root_dir = Path(sys.argv[1]).resolve()
venv_py = os.path.abspath(sys.argv[2])
home_dir = sys.argv[3]
plugin_dir = root_dir / "plugin"

# 5.1 sidecar.json
sidecar_path = plugin_dir / "sidecars" / "mobile-bridge" / "sidecar.json"
sidecar_data = {
    "display_name": "手机端遥控网关 (Mobile Bridge)",
    "description": "托管本地 FastAPI 控制网关 (0.0.0.0:8789) 与 Cloudflare HTTP/2 5G 穿透隧道，支持局域网 Bonjour 与手机 5G 远程控制。",
    "command": "/bin/bash",
    "args": [str(root_dir / "start_mobile_bridge.sh")],
    "restart_policy": "always",
    "env": {
        "AGY_MOBILE_PORT": "8789",
        "NO_PROXY": "localhost,127.0.0.1,::1,.local",
        "PATH": f"{home_dir}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    },
}
sidecar_path.write_text(json.dumps(sidecar_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# 5.2 hooks.json
py_cmd = shlex.quote(venv_py)
hooks_path = plugin_dir / "hooks.json"
hooks_data = {
    "mobile-activity-sync": {
        "PreInvocation": [
            {
                "type": "command",
                "command": f"{py_cmd} ./hooks/notify_activity.py",
                "timeout": 3,
            }
        ]
    },
    "mobile-stop-notify": {
        "Stop": [
            {
                "type": "command",
                "command": f"{py_cmd} ./hooks/notify_stop.py",
                "timeout": 5,
            }
        ]
    },
    "mobile-high-risk-approval": {
        "PreToolUse": [
            {
                "matcher": "run_command",
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{py_cmd} ./hooks/remote_approval.py",
                        "timeout": 65,
                    }
                ],
            }
        ]
    },
}
hooks_path.write_text(json.dumps(hooks_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# 5.3 skills/mobile-remote/SKILL.md
skill_path = plugin_dir / "skills" / "mobile-remote" / "SKILL.md"
skill_content = f"""---
name: mobile-remote
description: "管理个人 Antigravity 手机遥控台：查看局域网与公网 5G 穿透状态、刷新 6 位配对码、检查 Cloudflare 隧道配置，或排查手机断连问题。"
disable-model-invocation: true
---

# Antigravity 手机遥控台运维助手

本技能用于快速运维位于 `{root_dir}` 的个人手机遥控台（本地端口 `8789`）。

## 常用操作清单

1. **查看状态与刷新 6 位配对码**：
   ```bash
   curl -sS --noproxy '*' "http://127.0.0.1:8789/api/auth/pair-info?refresh=true"
   cat "{root_dir}/server/data/tunnel_url.txt"
   ```
2. **核验本地与公网 5G 链路**：
   ```bash
   curl -sS --noproxy '*' "http://127.0.0.1:8789/api/health"
   REMOTE_URL="$(cat "{root_dir}/server/data/tunnel_url.txt" 2>/dev/null || true)"
   [ -n "$REMOTE_URL" ] && curl -sS "${{REMOTE_URL}}/api/health"
   ```
3. **手动启停双通道服务**（通常由 Antigravity Sidecar 自动托管）：
   ```bash
   "{root_dir}/start_mobile_bridge.sh"
   ```
4. **升级永久固定域名配置与运维文档**：
   - Token 与子域名配置位于 `{root_dir}/server/data/tunnel.env`（`0600` 权限，参考同目录 `tunnel.env.example`）；
   - 完整操作文档见 `{root_dir}/docs/永久固定域名配置指南.md`。
5. **一键吊销全部已配对手机凭证**：
   ```bash
   curl -sS --noproxy '*' -X POST "http://127.0.0.1:8789/api/auth/revoke-all"
   ```
"""
skill_path.write_text(skill_content, encoding="utf-8")
PYEOF

chmod +x \
  "$ROOT_DIR/install.sh" \
  "$ROOT_DIR/start_mobile_bridge.sh" \
  "$SERVER_DIR/run.py" \
  "$PLUGIN_DIR/hooks/notify_activity.py" \
  "$PLUGIN_DIR/hooks/notify_stop.py" \
  "$PLUGIN_DIR/hooks/remote_approval.py"

# 6. Mount & validate Antigravity Plugin
if [[ "$SKIP_PLUGIN" -eq 0 ]]; then
  PLUGINS_ROOT="$HOME/.gemini/config/plugins"
  TARGET_LINK="$PLUGINS_ROOT/antigravity-mobile-bridge"
  mkdir -p "$PLUGINS_ROOT"

  if [[ -L "$TARGET_LINK" ]]; then
    rm -f "$TARGET_LINK"
  elif [[ -e "$TARGET_LINK" ]]; then
    BACKUP="${TARGET_LINK}.bak.$(date +%Y%m%d%H%M%S)"
    echo "      Existing directory backed up to: $BACKUP"
    mv "$TARGET_LINK" "$BACKUP"
  fi
  ln -s "$PLUGIN_DIR" "$TARGET_LINK"
  echo "[6/6] Mounted Antigravity plugin: $TARGET_LINK -> $PLUGIN_DIR"

  if command -v agy >/dev/null 2>&1; then
    echo "      Running strict plugin validation (agy plugin validate --strict)..."
    agy plugin validate --strict "$PLUGIN_DIR"
    agy plugin enable antigravity-mobile-bridge >/dev/null 2>&1 || true
  else
    echo "      [Info] agy CLI not on PATH; restart Antigravity Desktop to auto-discover plugin."
  fi
else
  echo "[6/6] Skipped global plugin symlink (--skip-plugin)."
fi

echo ""
echo "================================================================"
echo "✅ Setup complete! Next steps:"
echo "1. Restart Antigravity Desktop (Sidecar auto-starts :8789 + 5G tunnel),"
echo "   or run manually: \"$ROOT_DIR/start_mobile_bridge.sh\""
echo "2. Scan the QR code with iPhone Camera (or open the URL in Safari & enter the 6-digit PIN)."
echo "3. In iPhone Safari, tap Share -> Add to Home Screen for the native iOS 27 Liquid Glass app!"
echo "================================================================"
