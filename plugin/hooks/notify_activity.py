#!/usr/bin/env python3
"""Antigravity PreInvocation Hook: syncs desktop activity to mobile (clears unread & marks running)."""

from __future__ import annotations

import json
import os
import sys
import urllib.request

BRIDGE_URL = f"http://127.0.0.1:{os.environ.get('AGY_MOBILE_PORT', '8789')}/api/hooks/activity"


def _post_local(url: str, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=1.0):
        pass


def main() -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        event = {}

    cid = str(event.get("conversationId") or "").strip()
    if cid:
        payload = {
            "conversation_id": cid,
            "event": "pre_invocation",
            "invocation_num": int(event.get("invocationNum") or 0),
            "ls_address": os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
            "csrf_token": os.environ.get("ANTIGRAVITY_CSRF_TOKEN", ""),
        }
        try:
            _post_local(BRIDGE_URL, payload)
        except Exception:
            # Never block or slow down Antigravity if bridge is stopped
            pass

    # PreInvocation contract: proceed immediately without injecting steps
    print("{}")


if __name__ == "__main__":
    main()
