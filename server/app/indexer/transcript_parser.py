"""Parser for Antigravity transcript.jsonl / transcript_full.jsonl and context metrics."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from app.config import get_context_window_for_model
from app.json_fast import loads_bytes

_STEP_INDEX_LINE_RE = re.compile(rb'"step_index"\s*:\s*(\d+)(?=[,\}\s])')


def _is_top_level_json_key(buf: bytes, key_pos: int) -> bool:
    """Return True iff `buf[key_pos]` starts a top-level object key (depth 1, outside strings)."""
    if key_pos == 1 and buf[0] == 123:  # Fast path: b'{"step_index":...'
        return True
    depth = 0
    in_str = False
    esc = False
    for b in buf[:key_pos]:
        if in_str:
            if esc:
                esc = False
            elif b == 92:  # '\\'
                esc = True
            elif b == 34:  # '"'
                in_str = False
        else:
            if b == 34:  # '"'
                in_str = True
            elif b == 123 or b == 91:  # '{' or '['
                depth += 1
            elif b == 125 or b == 93:  # '}' or ']'
                depth -= 1
    return depth == 1 and not in_str


def extract_top_level_step_index_bytes(raw_line: bytes) -> Optional[int]:
    """Extract top-level integer `step_index` from a JSONL line without full parsing on fast path.

    Requires a JSON delimiter after digits so slice edges never truncate numbers, verifies nesting
    depth == 1 outside strings so nested or quoted keys never collide, and falls back to
    `loads_bytes` when `step_index` sits past the scanned prefix.
    """
    n = len(raw_line)
    if n < 4:
        return None
    for limit in (256, 1024):
        head = raw_line[:limit] if n > limit else raw_line
        for m in _STEP_INDEX_LINE_RE.finditer(head):
            if _is_top_level_json_key(head, m.start()):
                return int(m.group(1))
        if n <= limit:
            break
    if b"step_index" not in raw_line and b"\\u" not in raw_line:
        return None
    try:
        obj = loads_bytes(raw_line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    idx = obj.get("step_index")
    if isinstance(idx, int) and not isinstance(idx, bool):
        return idx
    return None

_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_UPLOADED_MEDIA_RE = re.compile(r"The user has uploaded \d+ image\(s\):\s*((?:- [^\n]+\n?)+)", re.DOTALL)
_MEDIA_LINE_RE = re.compile(r"^-\s+(.+?)\s*$", re.MULTILINE)
_SYS_MSG_CONTENT_RE = re.compile(
    r"<SYSTEM_MESSAGE>\s*\[Message\][^\n]*?\bcontent=(.*?)\s*</SYSTEM_MESSAGE>",
    re.DOTALL,
)
_MOBILE_PREFIX = "[来自手机端]"
_MOBILE_INBOX_BLOCK_RE = re.compile(
    r"^\[手机端附件投喂：共 \d+ 个文件[^\]]*\]\n((?:\d+\.\s+.+\n?)+)",
    re.MULTILINE,
)
_MOBILE_INBOX_LINE_RE = re.compile(r"^\d+\.\s+(.+?)\s+\(([^)]+)\):\s+(.+?)\s*$")
_DEFAULT_EMPTY_ATTACH_PROMPT = "请先查看上述附件并简要说明你看到的核心内容，等待我下一步指令。"
_DESKTOP_QUOTE_HINT_RE = re.compile(r"\n*\[桌面端回显规范：.*\Z", re.DOTALL)
_MOBILE_ECHO_KATEX_RE = re.compile(
    r"^\s*(?:\${1,2}|\\\()[^\n]*?\\colorbox\{[^\n]*?📱[ \t]*手机指令[^\n]*(?:\${1,2}|\\\))[ \t]*\n+"
    r"(?:>[ \t]*[^\n]*(?:\n>[ \t]*[^\n]*)*\n*)?"
    r"(?:[ \t]*---[ \t]*\n*)?",
    re.MULTILINE,
)
_MOBILE_ECHO_ALERT_RE = re.compile(
    r"^\s*(?:>[ \t]*\[!(?:NOTE|IMPORTANT|TIP)\][ \t]*\n)?"
    r">[ \t]*(?:\*\*)?📱[ \t]*手机指令[^\n]*(?:\n>[ \t]*[^\n]*)*\n*",
    re.MULTILINE,
)
_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic"}


def strip_mobile_echo_block(content: str) -> str:
    """Remove leading desktop-only mobile-echo badge/alert block so mobile never duplicates it."""
    if not content or "📱" not in content[:260]:
        return content
    cleaned, count = _MOBILE_ECHO_KATEX_RE.subn("", content, count=1)
    if count == 0:
        cleaned = _MOBILE_ECHO_ALERT_RE.sub("", content, count=1)
    return cleaned.lstrip("\n")


def _describe_tool_call_cn(name: str, args: dict[str, Any]) -> str:
    """Turn a raw tool call into a crisp Chinese live-status string for mobile UI."""
    if name == "update_focus":
        focus = str(args.get("focus") or "").strip()
        if focus:
            return focus
    if name == "run_command":
        summary = str(args.get("toolSummary") or "").strip()
        if summary:
            return f"正在执行：{summary}"
        cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
        return f"正在运行命令：{cmd[:28]}" if cmd else "正在运行终端命令"
    if name == "read_file":
        p = str(args.get("Path") or args.get("path") or "").strip()
        return f"正在查看 {Path(p).name}" if p else "正在读取文件"
    if name in ("edit_file", "write_file"):
        p = str(args.get("Path") or args.get("path") or "").strip()
        verb = "修改" if name == "edit_file" else "写入"
        return f"正在{verb} {Path(p).name}" if p else f"正在{verb}文件"
    if name == "search_web":
        q = str(args.get("query") or "").strip()
        return f"正在联网检索：{q[:24]}" if q else "正在联网检索"
    if name == "invoke_subagent":
        role = str(args.get("Role") or args.get("TypeName") or "子代理").strip()
        return f"已派发：{role}"
    if name == "send_message":
        return "正在与子代理协作"
    if name == "call_mcp_tool":
        t = str(args.get("ToolName") or "").strip()
        return f"正在调用扩展：{t}" if t else "正在调用扩展工具"
    if name == "update_steps":
        steps = args.get("steps")
        if isinstance(steps, list):
            for st in steps:
                if isinstance(st, dict) and st.get("status") == "in_progress" and st.get("title"):
                    return str(st["title"]).strip()
        return "正在推进任务步骤"
    summary = str(args.get("toolSummary") or "").strip()
    if summary:
        return summary
    return f"正在执行 {name}"


def extract_live_activity(raw_rows: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Extract the live current-turn execution step from recent transcript rows."""
    if not raw_rows:
        return None

    # Locate the start of the latest user turn (USER_INPUT or mobile SYSTEM_MESSAGE)
    turn_start = 0
    for idx in range(len(raw_rows) - 1, -1, -1):
        rtype = raw_rows[idx].get("type")
        if rtype == "USER_INPUT":
            turn_start = idx + 1
            break
        if rtype == "SYSTEM_MESSAGE" and extract_mobile_bridge_message(
            str(raw_rows[idx].get("content", "") or "")
        ) is not None:
            turn_start = idx + 1
            break

    turn_rows = raw_rows[turn_start:]
    if not turn_rows:
        return None

    focus_label = ""
    latest_tool_label = ""
    latest_tool_name = ""
    latest_ts = ""
    tool_count = 0

    for row in turn_rows:
        if row.get("type") != "PLANNER_RESPONSE":
            continue
        ts = str(row.get("created_at") or "")
        if ts:
            latest_ts = ts
        raw_tools = row.get("tool_calls") or []
        if isinstance(raw_tools, list):
            for tc in raw_tools:
                if not isinstance(tc, dict):
                    continue
                name = str(tc.get("name") or "").strip()
                if not name:
                    continue
                args_raw = tc.get("args") or {}
                args_clean = (
                    {k: _unquote_arg(v) for k, v in args_raw.items()}
                    if isinstance(args_raw, dict)
                    else {}
                )
                label = _describe_tool_call_cn(name, args_clean)
                if name == "update_focus":
                    focus_label = label
                else:
                    tool_count += 1
                    latest_tool_name = name
                    latest_tool_label = label

    label = latest_tool_label or focus_label
    if not label:
        # Check if latest planner step has thinking text
        for row in reversed(turn_rows):
            if row.get("type") == "PLANNER_RESPONSE" and str(row.get("thinking") or "").strip():
                label = "正在深度思考方案…"
                break
    if not label:
        return None

    return {
        "label": label,
        "focus": focus_label,
        "tool_name": latest_tool_name,
        "step_count": tool_count,
        "updated_at": latest_ts,
    }


def _is_image_file(path_str: str, mime_type: str = "") -> bool:
    if mime_type.lower().startswith("image/"):
        return True
    return Path(path_str).suffix.lower() in _IMG_EXTS


def parse_mobile_attachments_block(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip internal `[手机端附件投喂...]` and `[桌面端回显规范...]` preambles cleanly."""
    if not text:
        return "", []
    cleaned_src = _DESKTOP_QUOTE_HINT_RE.sub("", text).strip()
    m = _MOBILE_INBOX_BLOCK_RE.search(cleaned_src)
    if not m:
        return cleaned_src, []

    attachments: list[dict[str, Any]] = []
    for line in m.group(1).splitlines():
        lm = _MOBILE_INBOX_LINE_RE.match(line.strip())
        if not lm:
            continue
        filename = lm.group(1).strip()
        mime_type = lm.group(2).strip()
        abs_path = lm.group(3).strip()
        attachments.append(
            {
                "filename": filename,
                "mime_type": mime_type,
                "path": abs_path,
                "is_image": _is_image_file(abs_path, mime_type),
            }
        )

    remainder = (cleaned_src[: m.start()] + cleaned_src[m.end() :]).strip()
    if remainder == _DEFAULT_EMPTY_ATTACH_PROMPT:
        remainder = ""
    return remainder, attachments


def extract_mobile_bridge_message(raw_content: str) -> Optional[str]:
    """Extract user text sent via `agentapi send-message` from a SYSTEM_MESSAGE wrapper."""
    if not raw_content or "<SYSTEM_MESSAGE>" not in raw_content:
        return None
    m = _SYS_MSG_CONTENT_RE.search(raw_content)
    if not m:
        return None
    body = m.group(1).strip()
    if body.startswith(_MOBILE_PREFIX):
        return body[len(_MOBILE_PREFIX):].strip()
    if body.startswith("[手机端附件投喂"):
        return body
    return None


def _unquote_arg(val: Any) -> Any:
    """Unwrap JSON-string-encoded tool argument values produced in transcript logs."""
    if not isinstance(val, str):
        return val
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] in "[{" and s[-1] in "]}")):
        try:
            return json.loads(s)
        except Exception:
            return val
    return val


def extract_clean_user_text(raw_content: str) -> tuple[str, list[str]]:
    """Extract readable user message and any referenced uploaded image paths."""
    if not raw_content:
        return "", []
    media_paths: list[str] = []
    m_media = _UPLOADED_MEDIA_RE.search(raw_content)
    if m_media:
        for line_match in _MEDIA_LINE_RE.finditer(m_media.group(1)):
            path_str = line_match.group(1).strip()
            if path_str:
                media_paths.append(path_str)

    m_req = _USER_REQUEST_RE.search(raw_content)
    if m_req:
        return m_req.group(1).strip(), media_paths

    # Strip trailing <ADDITIONAL_METADATA> if <USER_REQUEST> wrapper is absent
    idx = raw_content.find("<ADDITIONAL_METADATA>")
    if idx != -1:
        return raw_content[:idx].strip(), media_paths
    return raw_content.strip(), media_paths


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL file defensively using fast UTF-8 bytes parsing, skipping partial lines."""
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("rb") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    obj = loads_bytes(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except ValueError:
                    # Tail line may still be flushing mid-write
                    continue
    except OSError:
        return []
    return rows


def hydrate_full_rows(
    compact_rows: list[dict[str, Any]],
    transcript_path: Path,
    only_indices: Optional[set[int]] = None,
) -> list[dict[str, Any]]:
    """Replace truncated fields using sibling transcript_full.jsonl with byte pre-filtering."""
    full_path = transcript_path.with_name("transcript_full.jsonl")
    if not full_path.exists():
        return compact_rows

    needed = {
        int(r["step_index"])
        for r in compact_rows
        if r.get("truncated_fields")
        and "step_index" in r
        and (only_indices is None or int(r["step_index"]) in only_indices)
    }
    if not needed:
        return compact_rows

    full_candidates: dict[int, list[dict[str, Any]]] = {}
    try:
        with full_path.open("rb") as fh:
            for raw_line in fh:
                if len(raw_line) < 4:
                    continue
                idx_guess = extract_top_level_step_index_bytes(raw_line)
                if idx_guess is None or idx_guess not in needed:
                    continue
                try:
                    obj = loads_bytes(raw_line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                idx = obj.get("step_index")
                if isinstance(idx, int) and not isinstance(idx, bool) and idx in needed:
                    bucket = full_candidates.get(idx)
                    if bucket is None:
                        full_candidates[idx] = [obj]
                    else:
                        bucket.append(obj)
    except OSError:
        return compact_rows

    exact_seen: dict[tuple[int, str, str], int] = {}
    type_seen: dict[tuple[int, str], int] = {}
    out: list[dict[str, Any]] = []
    for r in compact_rows:
        idx = r.get("step_index")
        if not isinstance(idx, int) or isinstance(idx, bool) or idx not in full_candidates:
            out.append(r)
            continue
        rtype = str(r.get("type") or "")
        rts = str(r.get("created_at") or "")
        ekey = (idx, rtype, rts)
        tkey = (idx, rtype)
        e_occ = exact_seen.get(ekey, 0)
        exact_seen[ekey] = e_occ + 1
        t_occ = type_seen.get(tkey, 0)
        type_seen[tkey] = t_occ + 1
        if not r.get("truncated_fields"):
            out.append(r)
            continue
        cands = full_candidates[idx]
        matched: Optional[dict[str, Any]] = None
        if rts:
            exact_list = [
                c
                for c in cands
                if (not rtype or str(c.get("type") or "") == rtype)
                and str(c.get("created_at") or "") == rts
            ]
            if exact_list:
                matched = exact_list[min(e_occ, len(exact_list) - 1)]
        if matched is None:
            type_list = [
                c for c in cands if not rtype or str(c.get("type") or "") == rtype
            ]
            if type_list:
                matched = type_list[min(t_occ, len(type_list) - 1)]
        out.append(matched if matched is not None else r)
    return out


def extract_modified_files(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract deduplicated files modified by write_file / edit_file tool calls."""
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        tool_calls = row.get("tool_calls")
        if not isinstance(tool_calls, list):
            continue
        ts = row.get("created_at", "")
        step_index = int(row.get("step_index", 0))
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("name", ""))
            if name not in ("write_file", "edit_file"):
                continue
            args = tc.get("args") or {}
            if not isinstance(args, dict):
                continue
            raw_path = _unquote_arg(args.get("Path") or args.get("path"))
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            path_str = raw_path.strip()
            entry = seen.get(path_str)
            if entry:
                entry["edit_count"] += 1
                entry["last_step"] = step_index
                entry["last_tool"] = name
                entry["updated_at"] = ts
            else:
                seen[path_str] = {
                    "path": path_str,
                    "name": Path(path_str).name,
                    "edit_count": 1,
                    "last_step": step_index,
                    "last_tool": name,
                    "updated_at": ts,
                }
    result = list(seen.values())
    result.sort(key=lambda x: x["last_step"], reverse=True)
    return result


def compute_context_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute exact per-conversation Context Panel metrics from transcript rows.

    Matches the Antigravity context panel semantics:
    - context_used_tokens = latest cache_read_tokens + latest input_tokens
    - cache_hit_rate = latest cache_read_tokens / context_used_tokens * 100
    - context_used_percent = context_used_tokens / context_limit_tokens * 100
    - cumulative_total_tokens = sum(input_tokens + cache_read_tokens + output_tokens)
    - cumulative_new_tokens = sum(input_tokens + output_tokens)
    """
    latest_model: Optional[str] = None
    latest_cache_read = 0
    latest_input = 0
    latest_output = 0

    cumulative_total = 0
    cumulative_new = 0
    model_calls = 0
    user_turns = 0

    for row in rows:
        rtype = row.get("type")
        if rtype == "USER_INPUT":
            user_turns += 1
        elif rtype == "SYSTEM_MESSAGE":
            if extract_mobile_bridge_message(str(row.get("content", ""))) is not None:
                user_turns += 1
        elif rtype == "PLANNER_RESPONSE":
            has_tokens = (
                "input_tokens" in row
                or "cache_read_tokens" in row
                or "output_tokens" in row
            )
            if row.get("model"):
                latest_model = str(row["model"])
            if has_tokens:
                inp = int(row.get("input_tokens") or 0)
                cache_r = int(row.get("cache_read_tokens") or 0)
                out = int(row.get("output_tokens") or 0)
                latest_input = inp
                latest_cache_read = cache_r
                latest_output = out
                cumulative_total += inp + cache_r + out
                cumulative_new += inp + out
                model_calls += 1

    context_used = latest_cache_read + latest_input
    context_limit = get_context_window_for_model(latest_model, observed_used=context_used)
    used_percent = round((context_used / context_limit) * 100.0, 1) if context_limit > 0 else 0.0
    cache_hit_rate = round((latest_cache_read / context_used) * 100.0, 1) if context_used > 0 else 0.0

    return {
        "model": latest_model,
        "context_used_tokens": context_used,
        "context_limit_tokens": context_limit,
        "context_used_percent": min(used_percent, 100.0),
        "cache_hit_rate": cache_hit_rate,
        "cache_read_tokens": latest_cache_read,
        "last_input_tokens": latest_input,
        "last_output_tokens": latest_output,
        "cumulative_total_tokens": cumulative_total,
        "cumulative_new_tokens": cumulative_new,
        "model_calls": model_calls,
        "user_turns": user_turns,
    }


def normalize_step(row: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Convert raw transcript JSONL row into a compact mobile-friendly step object."""
    step_index = int(row.get("step_index", 0))
    source = str(row.get("source", ""))
    rtype = str(row.get("type", ""))
    status = str(row.get("status", "DONE"))
    created_at = str(row.get("created_at", ""))
    truncated = bool(row.get("truncated_fields"))

    if rtype == "USER_INPUT":
        raw_text, media_paths = extract_clean_user_text(str(row.get("content", "")))
        text, attachments = parse_mobile_attachments_block(raw_text)
        seen_paths = {a["path"] for a in attachments}
        # Also include media objects if present in the row
        raw_media = row.get("media")
        if isinstance(raw_media, list):
            for item in raw_media:
                if isinstance(item, str) and item not in media_paths:
                    media_paths.append(item)
                elif isinstance(item, dict):
                    uri = item.get("uri") or item.get("path")
                    if isinstance(uri, str):
                        clean_uri = uri.removeprefix("file://")
                        if clean_uri not in media_paths:
                            media_paths.append(clean_uri)
        for mp in media_paths:
            if mp not in seen_paths:
                seen_paths.add(mp)
                attachments.append(
                    {
                        "filename": Path(mp).name,
                        "mime_type": "image/jpeg" if _is_image_file(mp) else "application/octet-stream",
                        "path": mp,
                        "is_image": _is_image_file(mp),
                    }
                )
        return {
            "step_index": step_index,
            "kind": "user",
            "status": status,
            "created_at": created_at,
            "content": text,
            "media": media_paths,
            "attachments": attachments,
            "truncated": truncated,
        }

    if rtype == "PLANNER_RESPONSE":
        raw_tools = row.get("tool_calls") or []
        tools: list[dict[str, Any]] = []
        if isinstance(raw_tools, list):
            for tc in raw_tools:
                if not isinstance(tc, dict):
                    continue
                args_raw = tc.get("args") or {}
                args_clean = (
                    {k: _unquote_arg(v) for k, v in args_raw.items()}
                    if isinstance(args_raw, dict)
                    else {}
                )
                tools.append(
                    {
                        "name": str(tc.get("name", "")),
                        "args": args_clean,
                    }
                )
        content = strip_mobile_echo_block(str(row.get("content", "") or ""))
        thinking = str(row.get("thinking", "") or "")
        return {
            "step_index": step_index,
            "kind": "assistant",
            "status": status,
            "created_at": created_at,
            "model": row.get("model"),
            "content": content,
            "thinking": thinking,
            "tool_calls": tools,
            "usage": {
                "input_tokens": int(row.get("input_tokens") or 0),
                "cache_read_tokens": int(row.get("cache_read_tokens") or 0),
                "output_tokens": int(row.get("output_tokens") or 0),
            },
            "truncated": truncated,
        }

    if rtype == "GENERIC":
        content = str(row.get("content", "") or "")
        preview = content if len(content) <= 1200 else (content[:1200] + "\n…（已折叠，点击展开全文）")
        return {
            "step_index": step_index,
            "kind": "tool_result",
            "status": status,
            "created_at": created_at,
            "content": preview,
            "truncated": truncated or len(content) > 1200,
        }

    if rtype in ("ERROR_MESSAGE", "CHECKPOINT"):
        return {
            "step_index": step_index,
            "kind": "system",
            "subtype": rtype.lower(),
            "status": status,
            "created_at": created_at,
            "content": str(row.get("content", "") or ""),
            "truncated": truncated,
        }

    if rtype == "SYSTEM_MESSAGE":
        mobile_msg = extract_mobile_bridge_message(str(row.get("content", "") or ""))
        if mobile_msg is not None:
            clean_msg, attachments = parse_mobile_attachments_block(mobile_msg)
            return {
                "step_index": step_index,
                "kind": "user",
                "origin": "mobile",
                "status": status,
                "created_at": created_at,
                "content": clean_msg,
                "media": [a["path"] for a in attachments],
                "attachments": attachments,
                "truncated": truncated,
            }
        return None

    # Skip low-level internal notifications
    return None


def summarize_conversation_from_rows(rows: list[dict[str, Any]]) -> tuple[str, str, str, str]:
    """Derive fallback (title, summary, created_at, updated_at) from transcript rows."""
    first_user = ""
    last_snippet = ""
    created_at = ""
    updated_at = ""

    for row in rows:
        ts = str(row.get("created_at", ""))
        if ts:
            if not created_at:
                created_at = ts
            updated_at = ts
        rtype = row.get("type")
        if rtype == "USER_INPUT":
            text, _ = extract_clean_user_text(str(row.get("content", "")))
            if text:
                if not first_user:
                    first_user = text
                last_snippet = text
        elif rtype == "PLANNER_RESPONSE":
            c = strip_mobile_echo_block(str(row.get("content", "") or "")).strip()
            if c:
                last_snippet = c

    title = first_user.splitlines()[0].strip()[:80] if first_user else "(未命名会话)"
    summary = " ".join(last_snippet.split())[:160]
    return title, summary, created_at, updated_at
