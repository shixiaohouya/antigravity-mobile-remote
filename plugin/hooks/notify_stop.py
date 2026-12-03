#!/usr/bin/env python3
"""Antigravity Stop Hook: notifies connected mobile PWA & refreshes live LS credentials."""

from __future__ import annotations

import json
import os
import sys
import urllib.request

BRIDGE_URL = f"http://127.0.0.1:{os.environ.get('AGY_MOBILE_PORT', '8789')}/api/hooks/stop"


def _post_local(url: str, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Empty ProxyHandler guarantees localhost calls never route through macOS system proxy
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=2.0):
        pass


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
            _post_local(BRIDGE_URL, payload)
    except Exception:
        # Never block or fail Antigravity if mobile bridge is stopped
        pass

    # Stop hook contract: empty/allow stops normally
    print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
