#!/usr/bin/env python3
"""Entrypoint for Antigravity Mobile Bridge server."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

# Ensure `server/` is on sys.path when invoked from any working directory
SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import segno
import uvicorn

from app.auth import AuthManager
from app.config import detect_lan_ipv4, load_settings


def print_pairing_banner(force_new: bool = False) -> None:
    cfg = load_settings()
    auth = AuthManager(cfg.auth_path)
    pairing = auth.get_active_pairing(force_new=force_new)
    lan_ip = detect_lan_ipv4()
    bonjour_url = f"http://{cfg.bonjour_host}:{cfg.port}"
    pair_url = f"{bonjour_url}/?pair={pairing['qr_secret']}"

    print("=" * 60)
    print("Antigravity Mobile Bridge 已就绪")
    print(f"  局域网固定地址 (Bonjour): {bonjour_url}")
    if lan_ip:
        print(f"  当前 Wi-Fi 局域网 IP   : http://{lan_ip}:{cfg.port}")
    print(f"  6 位配对 PIN 码        : {pairing['pin']}  (10 分钟有效)")
    print(f"  扫码配对链接           : {pair_url}")
    print("-" * 60)
    segno.make(pair_url, error="m").terminal(compact=True)
    print("=" * 60)


class _QuietHealthAccessFilter(logging.Filter):
    """Suppress noisy high-frequency loopback health & stop-status access log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return "/api/health" not in msg and "/api/hooks/stop-status/" not in msg


def _pick_uvicorn_accel() -> tuple[str, str]:
    loop_impl = "auto"
    http_impl = "auto"
    try:
        import uvloop  # noqa: F401
        loop_impl = "uvloop"
    except ImportError:
        pass
    try:
        import httptools  # noqa: F401
        http_impl = "httptools"
    except ImportError:
        pass
    return loop_impl, http_impl


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Mobile Bridge Server")
    parser.add_argument("--host", default=os.environ.get("AGY_MOBILE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AGY_MOBILE_PORT", "8789")))
    parser.add_argument("--print-pair", action="store_true", help="Print pairing PIN/QR and exit")
    parser.add_argument("--refresh-pair", action="store_true", help="Rotate pairing PIN/QR")
    args = parser.parse_args()

    os.environ["AGY_MOBILE_HOST"] = args.host
    os.environ["AGY_MOBILE_PORT"] = str(args.port)

    if args.print_pair:
        print_pairing_banner(force_new=args.refresh_pair)
        return

    print_pairing_banner(force_new=args.refresh_pair)
    logging.getLogger("uvicorn.access").addFilter(_QuietHealthAccessFilter())
    loop_impl, http_impl = _pick_uvicorn_accel()
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        loop=loop_impl,
        http=http_impl,
        log_level="info",
        access_log=True,
        timeout_graceful_shutdown=2,
        # Keep origin HTTP/1.1 keep-alive sockets open longer than cloudflared's 90s pool timeout
        # to eliminate intermittent "http: server closed idle connection" 502 drops.
        timeout_keep_alive=120,
    )


if __name__ == "__main__":
    main()
