#!/usr/bin/env bash
set -euo pipefail

# Antigravity Sidecars run with minimal PATH; explicitly include user local, Homebrew & Antigravity bins
export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${HOME}/.gemini/antigravity/bin:${PATH:-/usr/bin:/bin}"

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVER_DIR="$ROOT_DIR/server"
VENV_PY="$SERVER_DIR/.venv/bin/python"
PORT="${AGY_MOBILE_PORT:-8789}"
ENABLE_TUNNEL=1

for arg in "$@"; do
  case "$arg" in
    --no-tunnel) ENABLE_TUNNEL=0 ;;
    --port=*) PORT="${arg#*=}" ;;
  esac
done

if [[ ! -x "$VENV_PY" ]]; then
  echo "[错误] 未找到 Python 虚拟环境：$VENV_PY"
  echo "请先运行一次安装脚本：\"$ROOT_DIR/install.sh\""
  exit 1
fi

export AGY_MOBILE_HOST="0.0.0.0"
export AGY_MOBILE_PORT="$PORT"
export NO_PROXY="localhost,127.0.0.1,::1,.local"
export no_proxy="$NO_PROXY"

# Cleanly replace any stale previous instance of this bridge on the same port
pkill -f "run\.py --host 0\.0\.0\.0 --port ${PORT}" 2>/dev/null || true
pkill -f "cloudflared tunnel --protocol http2 --no-autoupdate" 2>/dev/null || true
sleep 0.6

SERVER_PID=""
TUNNEL_PID=""

cleanup() {
  if [[ -n "$TUNNEL_PID" ]] && kill -0 "$TUNNEL_PID" 2>/dev/null; then
    kill "$TUNNEL_PID" 2>/dev/null || true
  fi
  if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

cd "$SERVER_DIR"
"$VENV_PY" run.py --host 0.0.0.0 --port "$PORT" &
SERVER_PID=$!

# Wait until local server is healthy (up to 30s)
SERVER_READY=0
for _ in $(seq 1 120); do
  if curl -sS --noproxy '*' "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    SERVER_READY=1
    break
  fi
  sleep 0.25
done

if [[ "$SERVER_READY" -ne 1 ]]; then
  echo "[错误] 本地服务未能在 30s 内就绪"
  exit 1
fi

if [[ "$ENABLE_TUNNEL" -eq 1 ]] && command -v cloudflared >/dev/null 2>&1; then
  TUNNEL_LOG="$SERVER_DIR/data/cloudflared.log"
  TUNNEL_ENV="$SERVER_DIR/data/tunnel.env"
  CLOUDFLARE_TUNNEL_TOKEN=""
  PERMANENT_DOMAIN=""
  if [[ -f "$TUNNEL_ENV" ]]; then
    # shellcheck disable=SC1090
    source "$TUNNEL_ENV"
  fi

  print_remote_banner() {
    local remote_url="$1"
    local mode_label="$2"
    echo "$remote_url" > "$SERVER_DIR/data/tunnel_url.txt"
    SERVER_DIR="$SERVER_DIR" "$VENV_PY" - "$remote_url" "$PORT" "$mode_label" << 'PYEOF'
import os, sys, segno
sys.path.insert(0, os.environ["SERVER_DIR"])
from app.auth import AuthManager
from app.config import detect_lan_ipv4, load_settings

remote_url = sys.argv[1].rstrip("/")
port = sys.argv[2]
mode_label = sys.argv[3]
cfg = load_settings()
pairing = AuthManager(cfg.auth_path).get_active_pairing()
pin = pairing.get("pin", "")
qr_secret = pairing.get("qr_secret", "")
lan_ip = detect_lan_ipv4()
pair_link = f"{remote_url}/?pair={qr_secret}" if qr_secret else remote_url
print("\n" + "=" * 64, flush=True)
print(f"5G 远程 HTTPS 穿透已就绪（{mode_label} · 手机 5G 免代理直连）", flush=True)
print(f"  5G 远程访问地址 : {remote_url}", flush=True)
print(f"  5G 一键扫码配对 : {pair_link}", flush=True)
print(f"  在家局域网地址  : http://{cfg.bonjour_host}:{port}", flush=True)
if lan_ip:
    print(f"  当前 Wi-Fi IP   : http://{lan_ip}:{port}", flush=True)
print(f"  6 位配对 PIN 码 : {pin}", flush=True)
print("-" * 64, flush=True)
segno.make(pair_link, error="m").terminal(compact=True)
print("=" * 64 + "\n", flush=True)
PYEOF
  }

  if [[ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]]; then
    start_named_tunnel() {
      : > "$TUNNEL_LOG"
      echo ""
      echo "检测到方案 A 永久固定域名配置，正在启动 Cloudflare Named Tunnel (HTTP/2)..."
      cloudflared tunnel --protocol http2 --no-autoupdate run --token "$CLOUDFLARE_TUNNEL_TOKEN" >"$TUNNEL_LOG" 2>&1 &
      TUNNEL_PID=$!
      sleep 2
      if [[ -n "${PERMANENT_DOMAIN:-}" ]]; then
        CLEAN_HOST="${PERMANENT_DOMAIN#https://}"
        CLEAN_HOST="${CLEAN_HOST#http://}"
        print_remote_banner "https://${CLEAN_HOST}" "方案A永久固定域名"
      fi
    }

    start_named_tunnel

    # Watchdog for Named Tunnel: auto-restart if cloudflared unexpectedly exits
    (
      while kill -0 "$SERVER_PID" 2>/dev/null; do
        sleep 15
        if ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
          echo "[自愈] 检测到永久隧道进程退出，3 秒后自动重拉..."
          sleep 3
          start_named_tunnel
        fi
      done
    ) &
  else
    start_quick_tunnel() {
      : > "$TUNNEL_LOG"
      echo ""
      echo "正在启动 Cloudflare HTTP/2 临时 5G 穿透通道（配置 server/data/tunnel.env 可升级永久域名）..."
      cloudflared tunnel --protocol http2 --no-autoupdate --url "http://127.0.0.1:${PORT}" >"$TUNNEL_LOG" 2>&1 &
      TUNNEL_PID=$!

      REMOTE_URL=""
      for _ in $(seq 1 60); do
        REMOTE_URL=$(grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$TUNNEL_LOG" | head -n 1 || true)
        if [[ -n "$REMOTE_URL" ]]; then
          break
        fi
        sleep 0.5
      done

      if [[ -n "$REMOTE_URL" ]]; then
        print_remote_banner "$REMOTE_URL" "免费临时通道"
      else
        echo "[提示] Cloudflare 隧道未在 30s 内返回地址，请查看日志: $TUNNEL_LOG"
      fi
    }

    start_quick_tunnel

    # Watchdog: if Mac switches Wi-Fi and Cloudflare invalidates the anonymous quick tunnel, auto-rebuild
    (
      while kill -0 "$SERVER_PID" 2>/dev/null; do
        sleep 10
        if grep -q "Unauthorized: Tunnel not found" "$TUNNEL_LOG" 2>/dev/null || ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
          echo "[自愈] 检测到换网导致临时隧道失效，正在自动重建..."
          kill "$TUNNEL_PID" 2>/dev/null || true
          sleep 1
          start_quick_tunnel
        fi
      done
    ) &
  fi
fi

wait "$SERVER_PID"
