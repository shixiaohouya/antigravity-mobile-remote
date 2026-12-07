#!/usr/bin/env python3
"""Antigravity PreToolUse Hook: routes high-risk run_command approvals to connected iPhone."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

BRIDGE_PORT = os.environ.get("AGY_MOBILE_PORT", "8789")
BRIDGE_URL = f"http://127.0.0.1:{BRIDGE_PORT}/api/hooks/pre-tool"
STOP_STATUS_URL_PREFIX = f"http://127.0.0.1:{BRIDGE_PORT}/api/hooks/stop-status/"


def _is_mobile_stop_requested(conversation_id: str) -> bool:
    cid = (conversation_id or "").strip()
    if not cid:
        return False
    try:
        req = urllib.request.Request(f"{STOP_STATUS_URL_PREFIX}{cid}", method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=0.45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("stop_requested"))
    except Exception:
        return False

HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^|[;&|\s])rm\s+-[a-zA-Z]*[rf][a-zA-Z]*\b"), "强制删除本地文件或目录"),
    (re.compile(r"(^|[;&|\s])sudo\s+"), "使用管理员（sudo）权限执行系统命令"),
    (re.compile(r"\bgit\s+push\b"), "推送本地代码到 Git 远程仓库"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "强制重置代码仓库（将清空未提交修改）"),
    (re.compile(r"\b(mkfs|diskutil\s+erase|dd\s+if=|shutdown|reboot)\b"), "执行系统或磁盘级高危操作"),
    (re.compile(r"\bchmod\s+-R\s+777\b"), "递归开放目录全部读写执行权限"),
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
    cid = str(event.get("conversationId") or "").strip()

    # Fast mobile Stop-brake (<2ms loopback): immediately deny ANY mutating/spawning tool after Stop tap
    if cid and _is_mobile_stop_requested(cid):
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": "用户已从手机端点击停止，请立即中止当前任务的一切后续工具调用与修改，简短确认停下即可。",
                },
                ensure_ascii=False,
            )
        )
        return

    # Non-run_command tools (write_file/edit_file/invoke_subagent/...) pass straight through when not stopped
    if tool_name and tool_name != "run_command":
        print(json.dumps({"decision": "allow"}))
        return

    cmd_line = str(args.get("CommandLine") or args.get("command") or "").strip()

    risk_reason = detect_high_risk(cmd_line)
    if not risk_reason:
        # Fast path (<2ms): delegate normal commands to Antigravity default policy
        print(json.dumps({"decision": "allow"}))
        return

    workspace_name = ""
    ws_paths = event.get("workspacePaths")
    if isinstance(ws_paths, list) and ws_paths:
        workspace_name = os.path.basename(str(ws_paths[0]).rstrip("/\\"))
    if not workspace_name and event.get("cwd"):
        workspace_name = os.path.basename(str(event.get("cwd")).rstrip("/\\"))

    payload = {
        "conversation_id": str(event.get("conversationId") or ""),
        "tool_name": tool_name or "run_command",
        "command_preview": cmd_line[:400],
        "risk_reason": risk_reason,
        "workspace_name": workspace_name,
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
