#!/usr/bin/env python3
"""Antigravity Stop Hook: notifies connected mobile PWA & refreshes live LS credentials."""

from __future__ import annotations

import json
import os
import socket
import sys

BRIDGE_PORT = int(os.environ.get("AGY_MOBILE_PORT", "8789"))
BRIDGE_PATH = "/api/hooks/stop"


def _post_local(path: str, payload: dict, timeout: float = 2.0) -> None:
    """Direct loopback HTTP/1.1 POST via raw socket (saves ~29ms urllib/ssl import, bypasses proxies)."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    req = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{BRIDGE_PORT}\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii") + body
    with socket.create_connection(("127.0.0.1", BRIDGE_PORT), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(req)
        sock.recv(256)


def main() -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        event = {}

    payload = {
        "conversation_id": str(event.get("conversationId") or ""),
        "termination_reason": str(event.get("terminationReason") or "NO_TOOL_CALL"),
        "fully_idle": bool(event.get("fullyIdle", True)),
        "error": str(event.get("error") or ""),
        "last_user_input": str(event.get("lastUserInput") or "")[:300],
        "ls_address": os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
        "csrf_token": os.environ.get("ANTIGRAVITY_CSRF_TOKEN", ""),
    }

    try:
        if payload["conversation_id"]:
            _post_local(BRIDGE_PATH, payload, timeout=2.0)
    except Exception:
        # Never block or fail Antigravity if mobile bridge is stopped
        pass

    # Stop hook contract: empty/allow stops normally
    print('{"decision":"allow"}')


if __name__ == "__main__":
    main()
