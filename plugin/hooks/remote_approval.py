#!/usr/bin/env python3
"""Antigravity PreToolUse Hook: routes high-risk run_command approvals to connected iPhone."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

BRIDGE_URL = f"http://127.0.0.1:{os.environ.get('AGY_MOBILE_PORT', '8789')}/api/hooks/pre-tool"

HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^|[;&|\s])rm\s+-[a-zA-Z]*[rf][a-zA-Z]*\b"), "包含强制/递归删除命令 (rm -rf/-f)"),
    (re.compile(r"(^|[;&|\s])sudo\s+"), "需要管理员权限执行 (sudo)"),
    (re.compile(r"\bgit\s+push\b"), "对外推送代码到远程仓库 (git push)"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "强制重置工作区会丢失未提交修改 (git reset --hard)"),
    (re.compile(r"\b(mkfs|diskutil\s+erase|dd\s+if=|shutdown|reboot)\b"), "系统/磁盘级破坏性命令"),
    (re.compile(r"\bchmod\s+-R\s+777\b"), "全局开放文件权限 (chmod -R 777)"),
]


def detect_high_risk(command_line: str) -> str:
    if not command_line:
        return ""
    for pat, reason in HIGH_RISK_PATTERNS:
        if pat.search(command_line):
            return reason
    return ""


def _request_mobile_decision(payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BRIDGE_URL,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=60.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return

    tool_call = event.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}
    cmd_line = str(args.get("CommandLine") or args.get("command") or "").strip()

    risk_reason = detect_high_risk(cmd_line)
    if not risk_reason:
        # Fast path (<2ms): delegate normal commands to Antigravity default policy
        print(json.dumps({"decision": "allow"}))
        return

    payload = {
        "conversation_id": str(event.get("conversationId") or ""),
        "tool_name": tool_name or "run_command",
        "command_preview": cmd_line[:400],
        "risk_reason": risk_reason,
        "timeout_seconds": 55,
        "require_mobile_online": True,
    }

    try:
        res = _request_mobile_decision(payload)
        decision = str(res.get("decision") or "ask")
        reason = str(res.get("reason") or risk_reason)
        if decision not in ("allow", "deny", "ask", "force_ask", "auto_approve"):
            decision = "ask"
        print(json.dumps({"decision": decision, "reason": reason}, ensure_ascii=False))
    except Exception:
        # Bridge offline or error: safely fall back to desktop confirmation
        print(json.dumps({"decision": "ask", "reason": risk_reason}, ensure_ascii=False))


if __name__ == "__main__":
    main()
