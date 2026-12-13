#!/usr/bin/env python3
"""Antigravity PreToolUse Hook: routes `ask_question` interactive choices to connected mobile PWA.

When no mobile client is online (`.mobile_online` absent), exits immediately with `allow` so
Antigravity Desktop renders its native question picker with zero delay. When a mobile client IS
online, forwards questions to the local bridge and returns the user's selected answers directly.
"""

from __future__ import annotations

import json
import os
import sys

from remote_approval import _http_local_json


def main() -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        print('{"decision":"allow"}')
        return

    tool_call = event.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    if tool_name and tool_name != "ask_question":
        print('{"decision":"allow"}')
        return

    args = tool_call.get("args") or {}
    questions = args.get("questions")
    if isinstance(questions, str):
        try:
            questions = json.loads(questions)
        except Exception:
            questions = []
    if not isinstance(questions, list) or not questions:
        print('{"decision":"allow"}')
        return

    cid = str(event.get("conversationId") or "").strip()
    workspace_name = ""
    ws_paths = event.get("workspacePaths")
    if isinstance(ws_paths, list) and ws_paths:
        workspace_name = os.path.basename(str(ws_paths[0]).rstrip("/\\"))
    if not workspace_name and event.get("cwd"):
        workspace_name = os.path.basename(str(event.get("cwd")).rstrip("/\\"))

    payload = {
        "conversation_id": cid,
        "workspace_name": workspace_name,
        "questions": questions,
        "timeout_seconds": 110,
        "require_mobile_online": True,
    }
    try:
        res = _http_local_json("POST", "/api/hooks/ask-question", payload, timeout=116.0)
        if res.get("answered") and res.get("reason"):
            print(
                json.dumps(
                    {"decision": "deny", "reason": str(res["reason"])},
                    ensure_ascii=False,
                )
            )
            return
        if res.get("decision") == "deny" and res.get("reason"):
            print(
                json.dumps(
                    {"decision": "deny", "reason": str(res["reason"])},
                    ensure_ascii=False,
                )
            )
            return
    except Exception:
        pass

    # Fallback cleanly to native desktop ask_question dialog
    print('{"decision":"allow"}')


if __name__ == "__main__":
    main()
