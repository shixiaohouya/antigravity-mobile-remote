#!/usr/bin/env python3
"""Antigravity PreToolUse Hook: routes high-risk run_command approvals to connected iPhone.

Uses raw loopback sockets (eliminating ~29ms `urllib.request`/`ssl` import overhead and immune to
system HTTP proxies) plus O(1) `.stop_active` sentinel check.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys

BRIDGE_PORT = int(os.environ.get("AGY_MOBILE_PORT", "8789"))
_DATA_DIR = os.environ.get(
    "AGY_MOBILE_DATA_DIR",
    os.path.normpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "server", "data")),
)
_STOP_SENTINEL = os.path.join(_DATA_DIR, ".stop_active")
_ALIVE_SENTINEL = os.path.join(_DATA_DIR, ".bridge_alive")
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_HTTP_STATUS_RE = re.compile(r"^HTTP/\d+\.\d+\s+(\d{3})(?:\s|$)")
_CHUNKED_TE_RE = re.compile(r"^transfer-encoding\s*:\s*.*\bchunked\b", re.IGNORECASE | re.MULTILINE)
_CONTENT_LENGTH_RE = re.compile(r"^content-length\s*:\s*(\d+)\s*$", re.IGNORECASE | re.MULTILINE)


def _decode_http_json(raw: bytes) -> dict:
    sep = raw.find(b"\r\n\r\n")
    if sep < 0:
        raise ValueError("Incomplete HTTP response headers")
    head_raw = raw[:sep].decode("latin-1", errors="ignore")
    status_line, _, header_block = head_raw.partition("\r\n")
    sm = _HTTP_STATUS_RE.match(status_line)
    if sm is None:
        raise ValueError(f"Malformed HTTP status line: {status_line[:64]!r}")
    status_code = int(sm.group(1))
    if not (200 <= status_code < 300):
        raise ValueError(f"Non-2xx HTTP status: {status_code}")

    body = raw[sep + 4 :]
    if _CHUNKED_TE_RE.search(header_block):
        out = bytearray()
        pos = 0
        blen = len(body)
        terminated = False
        while pos < blen:
            eol = body.find(b"\r\n", pos)
            if eol < 0:
                raise ValueError("Incomplete chunked size header")
            sz_tok = body[pos:eol].split(b";", 1)[0].strip()
            if not sz_tok:
                raise ValueError("Empty chunk size token")
            sz = int(sz_tok, 16)
            if sz < 0:
                raise ValueError("Negative chunk size")
            start = eol + 2
            if sz == 0:
                if body[start : start + 2] == b"\r\n" or body.find(b"\r\n\r\n", start) >= 0:
                    terminated = True
                    break
                raise ValueError("Missing chunked terminator CRLF")
            end = start + sz
            if end + 2 > blen or body[end : end + 2] != b"\r\n":
                raise ValueError("Truncated chunk payload")
            out.extend(body[start:end])
            pos = end + 2
        if not terminated:
            raise ValueError("Missing terminating zero chunk")
        body = bytes(out)
    else:
        cl_m = _CONTENT_LENGTH_RE.search(header_block)
        if cl_m is not None:
            expected_len = int(cl_m.group(1))
            if len(body) < expected_len:
                raise ValueError(f"Truncated HTTP body: got {len(body)}, expected {expected_len}")
            body = body[:expected_len]

    if not body:
        return {}
    parsed = json.loads(body.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object response")
    return parsed


def _http_local_json(
    method: str, path: str, payload: dict | None = None, *, timeout: float = 1.0
) -> dict:
    if not path.startswith("/") or any(ch in path for ch in ("\r", "\n", " ", "\t", "\x00")):
        raise ValueError("Unsafe HTTP request path")
    body = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if payload is not None
        else b""
    )
    headers = [
        f"{method} {path} HTTP/1.1",
        f"Host: 127.0.0.1:{BRIDGE_PORT}",
        "Connection: close",
    ]
    if payload is not None:
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(body)}")
    req = ("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + body
    chunks: list[bytes] = []
    with socket.create_connection(("127.0.0.1", BRIDGE_PORT), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(req)
        while True:
            part = sock.recv(4096)
            if not part:
                break
            chunks.append(part)
    return _decode_http_json(b"".join(chunks))


def _is_mobile_stop_requested(conversation_id: str) -> bool:
    cid = (conversation_id or "").strip()
    if not cid or not _SAFE_CID_RE.match(cid):
        return False
    # Zero-TCP fast path when bridge manages sentinel files and no stop brake is armed
    if os.path.exists(_ALIVE_SENTINEL) and not os.path.exists(_STOP_SENTINEL):
        return False
    try:
        data = _http_local_json("GET", f"/api/hooks/stop-status/{cid}", timeout=0.45)
        return bool(data.get("stop_requested"))
    except Exception:
        return False


HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^|[;&|\s])rm\s+-[a-zA-Z]*[rf][a-zA-Z]*\b"), "强制删除本地文件或目录"),
    (re.compile(r"(^|[;&|\s])sudo\s+"), "使用管理员（sudo）权限执行系统命令"),
    (re.compile(r"\bgit\s+push\b"), "推送本地代码到 Git 远程仓库"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "强制重置代码仓库（将清空未提交修改）"),
    (
        re.compile(r"\b(?:mkfs(?:\.[a-zA-Z0-9]+)?\b|diskutil\s+erase\w*\b|dd\s+if=|shutdown\b|reboot\b)"),
        "执行系统或磁盘级高危操作",
    ),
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
    return _http_local_json("POST", "/api/hooks/pre-tool", payload, timeout=60.0)


def main() -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        print('{"decision":"allow"}')
        return

    tool_call = event.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}
    cid = str(event.get("conversationId") or "").strip()

    # Fast mobile Stop-brake: immediately deny ANY mutating/spawning tool after Stop tap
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
        print('{"decision":"allow"}')
        return

    cmd_line = str(args.get("CommandLine") or args.get("command") or "").strip()

    risk_reason = detect_high_risk(cmd_line)
    if not risk_reason:
        print('{"decision":"allow"}')
        return

    workspace_name = ""
    ws_paths = event.get("workspacePaths")
    if isinstance(ws_paths, list) and ws_paths:
        workspace_name = os.path.basename(str(ws_paths[0]).rstrip("/\\"))
    if not workspace_name and event.get("cwd"):
        workspace_name = os.path.basename(str(event.get("cwd")).rstrip("/\\"))

    payload = {
        "conversation_id": cid,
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
