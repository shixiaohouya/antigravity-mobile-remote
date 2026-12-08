"""Focused correctness, stability & performance regression tests for P0+P1 optimizations."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.indexer.tail_engine import TranscriptTailEngine
from app.indexer.transcript_parser import (
    compute_context_metrics,
    extract_live_activity,
    extract_modified_files,
    read_jsonl,
)
from app.main import create_app
from app.watchers import KQueueWatcher


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    thumbs = data_dir / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    inbox = data_dir / "mobile-inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    app_data = tmp_path / "antigravity"
    brain = app_data / "brain"
    brain.mkdir(parents=True, exist_ok=True)
    (app_data / "annotations").mkdir(parents=True, exist_ok=True)
    cfg_dir = tmp_path / "config"
    projs = cfg_dir / "projects"
    projs.mkdir(parents=True, exist_ok=True)
    return Settings(
        host="127.0.0.1",
        port=8799,
        data_dir=data_dir,
        db_path=data_dir / "index.db",
        auth_path=data_dir / "auth.json",
        runtime_ls_path=data_dir / "runtime_ls.json",
        fallback_inbox_dir=inbox,
        thumbs_dir=thumbs,
        antigravity_app_data_dir=app_data,
        antigravity_config_dir=cfg_dir,
        projects_dir=projs,
        brain_dir=brain,
        agentapi_bin="agentapi",
        agy_bin="agy",
        local_hostname="test-mac",
    )


def test_tail_engine_incremental_partial_line_truncation_and_pread(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    cid = "conv-tail-1"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    compact = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"

    r0 = {
        "step_index": 0,
        "type": "USER_INPUT",
        "created_at": "2026-12-08T01:00:00Z",
        "content": "<USER_REQUEST>\n分析性能 示例 file://[placeholder]/invalid.md\n</USER_REQUEST>",
    }
    r1_compact = {
        "step_index": 1,
        "type": "PLANNER_RESPONSE",
        "created_at": "2026-12-08T01:00:02Z",
        "model": "gemini-4-neon",
        "input_tokens": 1000,
        "cache_read_tokens": 4000,
        "output_tokens": 300,
        "thinking": "short think...",
        "content": "trunc...",
        "truncated_fields": ["content", "thinking"],
        "tool_calls": [
            {"name": "edit_file", "args": {"Path": '"/tmp/demo.py"', "Replacement": '"BIG"' * 50}}
        ],
    }
    r1_full = {
        **r1_compact,
        "thinking": "COMPLETE DEEP THINKING TRACE",
        "content": "COMPLETE REPLY WITH [report.pdf](file:///tmp/demo%20disk/outside/report.pdf)",
        "truncated_fields": [],
    }
    r2_tool = {
        "step_index": 2,
        "type": "GENERIC",
        "created_at": "2026-12-08T01:00:03Z",
        "content": "tool output ignored by mobile UI",
    }

    # Write r0 + half of r1 (simulating mid-flush partial line)
    r1_line = json.dumps(r1_compact, ensure_ascii=False) + "\n"
    half = len(r1_line) // 2
    compact.write_text(json.dumps(r0, ensure_ascii=False) + "\n" + r1_line[:half], encoding="utf-8")
    full.write_text(
        json.dumps(r0, ensure_ascii=False) + "\n" + json.dumps(r1_full, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    eng = TranscriptTailEngine(brain, max_entries=8)
    s0 = eng.get_steps(cid, after_step=-1, include_full=True)
    assert s0["total_raw_steps"] == 1
    assert s0["latest_step_index"] == 0

    # Complete r1 + append r2
    with compact.open("a", encoding="utf-8") as fh:
        fh.write(r1_line[half:])
        fh.write(json.dumps(r2_tool, ensure_ascii=False) + "\n")

    s_full = eng.get_steps(cid, after_step=0, include_full=True)
    assert s_full["total_raw_steps"] == 3
    assert s_full["latest_step_index"] == 2
    asst = [x for x in s_full["steps"] if x["kind"] == "assistant"][0]
    assert asst["content"].startswith("COMPLETE REPLY WITH")
    assert asst["thinking"] == "COMPLETE DEEP THINKING TRACE"

    # Slim mode strips tool_result, usage, full args, and defers thinking when requested
    s_slim = eng.get_steps(cid, after_step=-1, include_full=True, slim=True, include_thinking=False)
    assert all(x["kind"] != "tool_result" for x in s_slim["steps"])
    slim_asst = [x for x in s_slim["steps"] if x["kind"] == "assistant"][0]
    assert slim_asst["has_thinking"] is True
    assert "thinking" not in slim_asst
    assert "args" not in slim_asst["tool_calls"][0]
    assert "demo.py" in slim_asst["tool_calls"][0]["summary"]
    assert eng.get_step_thinking(cid, 1) == "COMPLETE DEEP THINKING TRACE"

    # Reverse cursor pagination via before_step
    s_before = eng.get_steps(cid, before_step=2, limit=1, include_full=False)
    assert [x["step_index"] for x in s_before["steps"]] == [1]
    assert s_before["has_more_before"] is True

    # Referenced paths includes untruncated link from transcript_full.jsonl
    refs = eng.get_referenced_paths(cid)
    assert "/tmp/demo disk/outside/report.pdf" in refs

    # Exact parity against reference full parser
    raw_rows = read_jsonl(compact)
    assert s_full["context"] == compute_context_metrics(raw_rows)
    assert s_full["modified_files"] == extract_modified_files(raw_rows)
    assert s_full["live_activity"] == extract_live_activity(raw_rows)

    # Truncation/rewrite triggers clean rebuild
    compact.write_text(json.dumps(r0, ensure_ascii=False) + "\n", encoding="utf-8")
    s_rebuilt = eng.get_steps(cid, after_step=-1)
    assert s_rebuilt["total_raw_steps"] == 1
    assert s_rebuilt["modified_files"] == []


def test_store_bounded_connections_diff_upserts_and_bootstrap_etag(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    (cfg.projects_dir / "p1.json").write_text(
        json.dumps({"id": "p1", "name": "DemoProj", "projectResources": {"resources": []}}),
        encoding="utf-8",
    )

    app = create_app(cfg)
    store = app.state.store
    live_item = {
        "id": "c-1",
        "metadata": {"projectId": "p1", "createTime": "2026-12-08T01:00:00Z"},
        "annotations": {"title": "First"},
        "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T01:05:00Z"},
    }

    # Repeated identical syncs must NOT write to SQLite
    store.sync_projects()
    store.sync_projects()
    store.sync_projects()
    assert store.stats["project_upserts"] == 1
    assert store.stats["project_sync_skips"] >= 2

    rev1 = store.revision
    assert store.merge_live_conversations([live_item]) == 1
    writes_after_first = store.stats["conv_upserts"]
    rev2 = store.revision
    assert rev2 > rev1
    assert store.merge_live_conversations([live_item]) == 1
    assert store.merge_live_conversations([live_item]) == 1
    assert store.stats["conv_upserts"] == writes_after_first
    assert store.stats["conv_upsert_skips"] >= 2
    assert store.revision == rev2

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # /api/bootstrap returns unified deduplicated slim payload + ETag/304
        b1 = client.get("/api/bootstrap", headers=headers)
        assert b1.status_code == 200
        etag = b1.headers.get("etag")
        assert etag
        body = b1.json()
        assert body["recent_ids"] == ["c-1"]
        assert len(body["conversations"]) == 1
        assert "modified_files" not in body["conversations"][0]

        b2 = client.get("/api/bootstrap", headers={**headers, "If-None-Match": etag})
        assert b2.status_code == 304
        assert b2.content == b""

        # Same ETag/304 on /api/conversations & /api/projects/grouped
        c1 = client.get("/api/conversations?limit=50", headers=headers)
        assert c1.status_code == 200
        c2 = client.get("/api/conversations?limit=50", headers={**headers, "If-None-Match": c1.headers["etag"]})
        assert c2.status_code == 304

        # Connections stay strictly bounded (<= 1 writer + MAX_READ_POOL readers)
        assert store.open_connection_count() <= 1 + store.MAX_READ_POOL

        # Sentinels managed properly during live lifespan
        assert (cfg.data_dir / ".bridge_alive").is_file()
        assert not (cfg.data_dir / ".stop_active").exists()
        app.state.events.request_stop("c-1")
        assert (cfg.data_dir / ".stop_active").is_file()
        app.state.events.clear_stop("c-1")
        assert not (cfg.data_dir / ".stop_active").exists()

        # On-demand thinking endpoint
        logs = cfg.brain_dir / "c-1" / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (logs / "transcript.jsonl").write_text(
            json.dumps({
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "content": "hi",
                "thinking": "secret chain",
                "created_at": "2026-12-08T01:06:00Z",
            }) + "\n",
            encoding="utf-8",
        )
        th = client.get("/api/conversations/c-1/steps/3/thinking", headers=headers)
        assert th.status_code == 200
        assert th.json()["thinking"] == "secret chain"

    # After shutdown, all pooled connections & sentinels are cleanly closed/removed
    assert store.open_connection_count() == 0
    assert not (cfg.data_dir / ".bridge_alive").exists()


def test_kqueue_watcher_and_hook_sentinel_fast_path(tmp_path: Path) -> None:
    # 1. Verify KQueueWatcher wakes on file write (macOS BSD kqueue)
    watcher = KQueueWatcher()
    try:
        if watcher.active:
            target = tmp_path / "watch.txt"
            target.write_text("a\n", encoding="utf-8")
            hits: list[float] = []
            unwatch = watcher.watch(target, lambda: hits.append(time.monotonic()))
            with target.open("a", encoding="utf-8") as fh:
                fh.write("b\n")
                fh.flush()
            deadline = time.monotonic() + 1.0
            while not hits and time.monotonic() < deadline:
                time.sleep(0.01)
            unwatch()
            assert hits, "KQueueWatcher did not wake on file append"
    finally:
        watcher.close()

    # 2. Verify actual plugin hooks shell commands (supports fresh clones without hooks.json)
    plugin_dir = Path(__file__).resolve().parents[2] / "plugin"
    hooks_file = plugin_dir / "hooks.json"
    if not hooks_file.exists():
        hooks_file = plugin_dir / "hooks.json.example"
    hooks_cfg = json.loads(hooks_file.read_text(encoding="utf-8"))
    pre_rules = hooks_cfg["mobile-high-risk-approval"]["PreToolUse"]
    non_cmd = pre_rules[0]["hooks"][0]["command"]
    run_cmd = pre_rules[1]["hooks"][0]["command"]

    env = {**os.environ, "AGY_MOBILE_DATA_DIR": str(tmp_path), "AGY_MOBILE_PORT": "1"}
    # Fast-path non-run_command without .stop_active
    r_edit = subprocess.run(
        ["/bin/sh", "-c", non_cmd],
        cwd=str(plugin_dir),
        input=b'{"conversationId":"cid-1","toolCall":{"name":"edit_file","args":{"Path":"/a.py"}}}',
        capture_output=True,
        env=env,
        timeout=5,
    )
    assert r_edit.returncode == 0
    assert json.loads(r_edit.stdout.decode("utf-8"))["decision"] == "allow"

    # Safe run_command bypasses python3 completely
    r_safe = subprocess.run(
        ["/bin/sh", "-c", run_cmd],
        cwd=str(plugin_dir),
        input=b'{"conversationId":"cid-1","toolCall":{"name":"run_command","args":{"CommandLine":"git status -sb"}}}',
        capture_output=True,
        env=env,
        timeout=5,
    )
    assert r_safe.returncode == 0
    assert json.loads(r_safe.stdout.decode("utf-8"))["decision"] == "allow"

    # High-risk run_command falls through to remote_approval.py -> safely returns "ask" when bridge offline
    r_risk = subprocess.run(
        ["/bin/sh", "-c", run_cmd],
        cwd=str(plugin_dir),
        input=b'{"conversationId":"cid-1","toolCall":{"name":"run_command","args":{"CommandLine":"rm -rf /tmp/demo"}}}',
        capture_output=True,
        env=env,
        timeout=5,
    )
    assert r_risk.returncode == 0
    risk_out = json.loads(r_risk.stdout.decode("utf-8"))
    assert risk_out["decision"] == "ask"
    assert "删除" in risk_out["reason"]


def test_stream_hub_shared_fanout_single_parse(tmp_path: Path) -> None:
    from app.watchers import ConversationStreamHub

    brain = tmp_path / "brain"
    cid = "conv-fanout"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    tp = logs / "transcript.jsonl"
    tp.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>hi</USER_REQUEST>", "created_at": "2026-12-08T01:00:00Z"}) + "\n",
        encoding="utf-8",
    )
    eng = TranscriptTailEngine(brain, max_entries=4)

    async def _run() -> None:
        watcher = KQueueWatcher()
        reads = 0

        def _read(c: str, cur: int, slim: bool, inc_th: bool) -> dict:
            nonlocal reads
            reads += 1
            return eng.get_steps(c, after_step=cur, limit=50, slim=slim, include_thinking=inc_th)

        async def _ls(_c: str, _s: str) -> str:
            return "RUN_STATE_RUNNING"

        async def _subs(_c: str, discover_from_transcript: bool = False) -> list:
            return []

        hub = ConversationStreamHub(
            brain_dir=brain,
            watcher=watcher,
            read_steps_delta=_read,
            fetch_run_state=_ls,
            apply_stop_override=lambda _c, s: s,
            collect_subagents=_subs,
            on_new_steps=lambda _c, _s: None,
        )
        pairs = [hub.subscribe(cid, after_step=0, slim=True, include_thinking=False) for _ in range(10)]
        assert hub.active_channel_count == 1
        for sub, _ in pairs:
            frame = await asyncio.wait_for(sub.queue.get(), timeout=2.0)
            assert "event: update" in frame

        reads_before = reads
        with tp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "ok", "created_at": "2026-12-08T01:00:01Z"}) + "\n")
            fh.flush()
        for sub, _ in pairs:
            frame = await asyncio.wait_for(sub.queue.get(), timeout=2.0)
            assert '"content":"ok"' in frame
        # 10 identical-cursor subscribers must share a single delta parse!
        assert reads - reads_before == 1

        for _, unsub in pairs:
            unsub()
        await hub.shutdown()
        watcher.close()
        assert hub.active_channel_count == 0

    asyncio.run(_run())



def test_p0_1_step_index_256_boundary_and_nested_key_isolation(tmp_path: Path) -> None:
    from app.indexer.transcript_parser import extract_top_level_step_index_bytes, hydrate_full_rows

    brain = tmp_path / "brain"
    cid = "conv-p0-1"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    compact = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"

    # Build a full line where "step_index":1234 straddles byte 256 (head[:256] ends at "12")
    prefix = b'{"pad":"'
    mid = b'","step_index":1234,"type":"PLANNER_RESPONSE","created_at":"2026-12-08T01:02:00Z","content":"FULL_1234"}\n'
    pad_len = 256 - len(prefix) - len(b'","step_index":12')
    line_1234 = prefix + (b"x" * pad_len) + mid
    assert line_1234[:256].endswith(b'"step_index":12')
    assert extract_top_level_step_index_bytes(line_1234) == 1234

    # Nested object containing "step_index":12 before real top-level "step_index":99
    line_99 = (
        b'{"meta":{"step_index":12},"step_index":99,"type":"PLANNER_RESPONSE",'
        b'"created_at":"2026-12-08T01:03:00Z","content":"REAL_99"}\n'
    )
    assert extract_top_level_step_index_bytes(line_99) == 99

    # Escaped quoted key inside string before top-level 88
    line_88 = (
        b'{"note":"{\\"step_index\\":12}","step_index":88,"type":"PLANNER_RESPONSE",'
        b'"created_at":"2026-12-08T01:04:00Z","content":"REAL_88"}\n'
    )
    assert extract_top_level_step_index_bytes(line_88) == 88

    line_12 = (
        json.dumps(
            {
                "step_index": 12,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:01:00Z",
                "content": "REAL_12",
            }
        ).encode("utf-8")
        + b"\n"
    )
    full.write_bytes(line_12 + line_1234 + line_99 + line_88)

    c_rows = [
        {"step_index": 12, "type": "PLANNER_RESPONSE", "created_at": "2026-12-08T01:01:00Z", "content": "s12", "truncated_fields": ["content"]},
        {"step_index": 88, "type": "PLANNER_RESPONSE", "created_at": "2026-12-08T01:04:00Z", "content": "s88", "truncated_fields": ["content"]},
        {"step_index": 99, "type": "PLANNER_RESPONSE", "created_at": "2026-12-08T01:03:00Z", "content": "s99", "truncated_fields": ["content"]},
        {"step_index": 1234, "type": "PLANNER_RESPONSE", "created_at": "2026-12-08T01:02:00Z", "content": "short1234", "truncated_fields": ["content"]},
    ]
    compact.write_text("\n".join(json.dumps(r) for r in c_rows) + "\n", encoding="utf-8")

    eng = TranscriptTailEngine(brain, max_entries=4)
    got = eng.get_steps(cid, include_full=True, limit=0)["steps"]
    by_idx = {s["step_index"]: s["content"] for s in got}
    assert by_idx == {12: "REAL_12", 88: "REAL_88", 99: "REAL_99", 1234: "FULL_1234"}

    hyd = hydrate_full_rows(c_rows, compact, only_indices={1234, 12})
    assert {r["step_index"]: r["content"] for r in hyd} == {
        12: "REAL_12",
        88: "s88",
        99: "s99",
        1234: "FULL_1234",
    }

    # Corrupted span pointing to wrong step_index must safely fall back to compact_step
    st = eng._get_state(cid)
    with st.lock:
        st.hydrated_steps.clear()
        st.full_offsets[12] = st.full_offsets[99]
        fallback = st._hydrate_step_locked(0, 12, st.steps_compact[0])
        assert fallback["step_index"] == 12
        assert fallback["content"] == "s12"


def test_p0_2_non_monotonic_rollback_duplicate_step_index(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    cid = "conv-p0-2"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    compact = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"

    c_rows = [
        {"step_index": 395, "type": "USER_INPUT", "created_at": "2026-12-08T01:00:00Z", "content": "<USER_REQUEST>before</USER_REQUEST>"},
        {"step_index": 396, "type": "GENERIC", "created_at": "2026-12-08T01:00:01Z", "content": "trunc_tool", "truncated_fields": ["content"]},
        # Rollback from 396 -> 376, then another 396 of different type PLANNER_RESPONSE, then rollback trailing 380
        {"step_index": 376, "type": "USER_INPUT", "created_at": "2026-12-08T01:01:00Z", "content": "<USER_REQUEST>retry</USER_REQUEST>"},
        {"step_index": 396, "type": "PLANNER_RESPONSE", "created_at": "2026-12-08T01:01:05Z", "content": "trunc_asst", "thinking": "t...", "truncated_fields": ["content", "thinking"]},
        {"step_index": 380, "type": "USER_INPUT", "created_at": "2026-12-08T01:02:00Z", "content": "<USER_REQUEST>branch2</USER_REQUEST>"},
    ]
    f_rows = [
        {**c_rows[0]},
        {**c_rows[1], "content": "FULL_TOOL_396", "truncated_fields": []},
        {**c_rows[2]},
        {**c_rows[3], "content": "FULL_ASST_396", "thinking": "FULL_THINK_396", "truncated_fields": []},
        {**c_rows[4]},
    ]
    compact.write_text("\n".join(json.dumps(r) for r in c_rows) + "\n", encoding="utf-8")
    full.write_text("\n".join(json.dumps(r) for r in f_rows) + "\n", encoding="utf-8")

    eng = TranscriptTailEngine(brain, max_entries=4)
    res = eng.get_steps(cid, after_step=-1, include_full=True, limit=200)
    assert res["latest_step_index"] == 396
    s396 = [s for s in res["steps"] if s["step_index"] == 396]
    assert [s["kind"] for s in s396] == ["tool_result", "assistant"]
    assert s396[0]["content"] == "FULL_TOOL_396"
    assert s396[1]["content"] == "FULL_ASST_396"
    assert eng.get_step_thinking(cid, 396) == "FULL_THINK_396"

    # Reverse scan with limit > 0 must NOT early-break at trailing rolled-back 380 when after_step=390
    res_after = eng.get_steps(cid, after_step=390, include_full=True, limit=10)
    assert [s["step_index"] for s in res_after["steps"]] == [395, 396, 396]


def test_p0_3_full_jsonl_partial_line_does_not_advance_offset(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    cid = "conv-p0-3"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    compact = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"

    compact.write_text(
        json.dumps(
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:00Z",
                "content": "t6",
                "truncated_fields": ["content"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    full_line = (
        '{"type":"PLANNER_RESPONSE","created_at":"2026-12-08T01:00:00Z",'
        '"content":"FULL_6","tool_calls":[{"name":"read_file","args":{"Path":"\\"/tmp/demo disk/outside/tool_ref.png\\""}}],'
        '"step_index":6}\n'
    )
    # Cut before "step_index", "file://", and "tool_calls" appear
    cut = full_line.index('"content"')
    full.write_text(full_line[:cut], encoding="utf-8")

    eng = TranscriptTailEngine(brain, max_entries=4)
    first = eng.get_steps(cid, include_full=True)["steps"][0]
    assert first["content"] == "t6"
    assert "/tmp/demo disk/outside/tool_ref.png" not in eng.get_referenced_paths(cid)

    # Flush remainder of the line
    with full.open("a", encoding="utf-8") as fh:
        fh.write(full_line[cut:])

    second = eng.get_steps(cid, include_full=True)["steps"][0]
    assert second["content"] == "FULL_6"
    assert "/tmp/demo disk/outside/tool_ref.png" in eng.get_referenced_paths(cid)


def test_p0_4_hydration_generic_mobile_sysmsg_tool_calls_and_p2_empty_conv(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    cid = "conv-p0-4"
    logs = brain / cid / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    compact = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"

    eng = TranscriptTailEngine(brain, max_entries=4)
    # P2: empty conversation omits modified_files when include_modified_files=False
    empty_no_mod = eng.get_steps("conv-empty", include_modified_files=False)
    assert "modified_files" not in empty_no_mod

    mid_trunc_generic = ("A" * 700) + "<truncated 30966 bytes>" + ("Z" * 700)
    full_generic = ("A" * 700) + ("M" * 600) + ("Z" * 700)
    tail_trunc_mobile = "<SYSTEM_MESSAGE>\n[Message] timestamp=2026 content=[来自手机端]\n很长的指令被截断"
    full_mobile = "<SYSTEM_MESSAGE>\n[Message] timestamp=2026 content=[来自手机端]\n很长的指令完整全文\n</SYSTEM_MESSAGE>"
    fake_mobile = "<SYSTEM_MESSAGE>\n[Message] timestamp=2026 content=普通系统通知提及 [来自手机端] 但不是开头"
    full_fake_mobile = fake_mobile + "\n</SYSTEM_MESSAGE>"

    c_rows = [
        {"step_index": 1, "type": "GENERIC", "created_at": "2026-12-08T01:00:01Z", "content": mid_trunc_generic, "truncated_fields": ["content"]},
        {"step_index": 2, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-08T01:00:02Z", "content": tail_trunc_mobile, "truncated_fields": ["content"]},
        {"step_index": 3, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-08T01:00:03Z", "content": fake_mobile, "truncated_fields": ["content"]},
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-08T01:00:04Z",
            "content": "done",
            "tool_calls": [{"name": "write_file", "args": {"Path": '"/tmp/a.py"', "Content": '"trunc"'}}],
            "truncated_fields": ["tool_calls"],
        },
    ]
    f_rows = [
        {**c_rows[0], "content": full_generic, "truncated_fields": []},
        {**c_rows[1], "content": full_mobile, "truncated_fields": []},
        {**c_rows[2], "content": full_fake_mobile, "truncated_fields": []},
        {
            **c_rows[3],
            "tool_calls": [{"name": "write_file", "args": {"Path": '"/tmp/a.py"', "Content": '"FULL_CODE_BODY"'}}],
            "truncated_fields": [],
        },
    ]
    compact.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in c_rows) + "\n", encoding="utf-8")
    full.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in f_rows) + "\n", encoding="utf-8")

    # include_full=False keeps compact parity (tail-truncated SYSTEM_MESSAGE omitted)
    res_compact = eng.get_steps(cid, include_full=False)
    assert [s["step_index"] for s in res_compact["steps"]] == [1, 4]

    # include_full=True hydrates mid-truncated GENERIC, real mobile SYSTEM_MESSAGE (skips fake), and tool_calls
    res_full = eng.get_steps(cid, include_full=True, slim=False)
    assert [s["step_index"] for s in res_full["steps"]] == [1, 2, 4]
    assert "<truncated" not in res_full["steps"][0]["content"]
    assert "MMM" in res_full["steps"][0]["content"]
    assert res_full["steps"][1]["origin"] == "mobile"
    assert res_full["steps"][1]["content"] == "很长的指令完整全文"
    assert res_full["steps"][2]["tool_calls"][0]["args"]["Content"] == "FULL_CODE_BODY"

    # P2: mutating returned modified_files does not mutate internal state
    mods1 = res_full["modified_files"]
    mods1[0]["edit_count"] = 999
    mods2 = eng.get_steps(cid, include_full=False)["modified_files"]
    assert mods2[0]["edit_count"] == 1


def test_p0_5_stop_sentinel_ttl_expiry_and_timer(tmp_path: Path) -> None:
    from app.events import EventHub

    hub = EventHub(tmp_path / "notifications.json")
    sentinel = tmp_path / ".stop_active"
    hub.request_stop("conv-stopped", ttl_seconds=10.0)
    assert sentinel.is_file()
    # Force entry expiry
    hub._stop_requests["conv-stopped"] = (time.time() - 20.0, time.time() - 1.0)
    # Querying another conversation clears expired sentinel immediately
    assert hub.is_stop_requested("conv-other") is False
    assert not sentinel.exists()

    # Same for clear_stop on another conversation
    hub.request_stop("conv-stopped-2", ttl_seconds=10.0)
    assert sentinel.is_file()
    hub._stop_requests["conv-stopped-2"] = (time.time() - 20.0, time.time() - 1.0)
    hub.clear_stop("conv-other")
    assert not sentinel.exists()

    # Timer-driven auto cleanup with bound event loop (no manual polling)
    async def _run_timer() -> None:
        loop = asyncio.get_running_loop()
        hub.bind_runtime(loop)
        hub._stop_requests["conv-auto"] = (time.time(), time.time() + 0.08)
        hub._sync_stop_sentinel()
        assert sentinel.is_file()
        await asyncio.sleep(0.42)
        assert not sentinel.exists()
        hub.cleanup_sentinels()

    asyncio.run(_run_timer())


def test_p0_6_hook_unicode_escape_perf_crlf_http_and_regex(tmp_path: Path) -> None:
    import importlib.util

    import pytest

    plugin_dir = Path(__file__).resolve().parents[2] / "plugin"
    spec = importlib.util.spec_from_file_location(
        "remote_approval_mod", plugin_dir / "hooks" / "remote_approval.py"
    )
    assert spec and spec.loader
    ra = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ra)

    # 1. Regex variants including dd if=/..., diskutil erase*, mkfs.ext4, tabs & multi-spaces
    for cmd in (
        "dd if=/dev/zero of=/tmp/x",
        "dd\tif=/dev/urandom of=/tmp/y",
        "diskutil eraseDisk JHFS+ X disk2",
        "diskutil eraseVolume APFS Y disk3s1",
        "mkfs.ext4 /dev/sda1",
        "rm\t-rf /tmp/x",
        "sudo   ls",
        "git\tpush origin main",
        "git   reset\t--hard HEAD",
        "chmod\t-R   777 /tmp/x",
    ):
        assert ra.detect_high_risk(cmd), f"Missed high-risk command: {cmd!r}"
    for safe in ("git status -sb", "diskutil list", "rm note.txt", "echo dd if"):
        assert ra.detect_high_risk(safe) == "", f"False positive: {safe!r}"

    # 2. CRLF injection rejected before socket connect
    called = False

    def _boom(*_a, **_kw):
        nonlocal called
        called = True
        return {}

    orig_http = ra._http_local_json
    ra._http_local_json = _boom
    try:
        assert ra._is_mobile_stop_requested("abc HTTP/1.1\r\nX-Injected: evil\r\nIgnore:") is False
        assert called is False
    finally:
        ra._http_local_json = orig_http

    with pytest.raises(ValueError):
        ra._http_local_json("GET", "/api/hooks/stop-status/a\r\nX-Bad: 1")

    # 3. _decode_http_json status validation, chunked without space, Content-Length & terminator checks
    assert ra._decode_http_json(
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding:chunked\r\n\r\n15\r\n{\"stop_requested\":1}\n\r\n0\r\n\r\n"
    ) == {"stop_requested": 1}
    with pytest.raises(ValueError):
        ra._decode_http_json(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 2\r\n\r\n{}")
    with pytest.raises(ValueError):
        ra._decode_http_json(b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n{\"ok\":true}")
    with pytest.raises(ValueError):
        ra._decode_http_json(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n")
    with pytest.raises(ValueError):
        ra._decode_http_json(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n")

    # 4. hooks.json & hooks.json.example shell pre-filter catches \uXXXX escapes & stays fast on 194KB multiline JSON
    env = {**os.environ, "AGY_MOBILE_DATA_DIR": str(tmp_path), "AGY_MOBILE_PORT": "1"}
    for fname in ("hooks.json", "hooks.json.example"):
        cfg = json.loads((plugin_dir / fname).read_text(encoding="utf-8"))
        run_cmd = cfg["mobile-high-risk-approval"]["PreToolUse"][1]["hooks"][0]["command"]
        for raw_payload in (
            b'{"conversationId":"cid-1","toolCall":{"name":"run_command","args":{"CommandLine":"\\u0072m -rf /tmp/x"}}}',
            b'{"conversationId":"cid-1","toolCall":{"name":"run_command","args":{"CommandLine":"\\u0073udo ls"}}}',
            b'{"conversationId":"cid-1","toolCall":{"name":"run_command","args":{"CommandLine":"dd if\\u003d/dev/zero of=/tmp/x"}}}',
        ):
            proc = subprocess.run(
                ["/bin/sh", "-c", run_cmd],
                cwd=str(plugin_dir),
                input=raw_payload,
                capture_output=True,
                env=env,
                timeout=5,
            )
            assert proc.returncode == 0
            assert json.loads(proc.stdout.decode("utf-8"))["decision"] == "ask"

        # 194KB 4000-line benign JSON must complete quickly (IN=$(cat), no O(N^2) shell loop)
        big_lines = "\n".join(f'  "k{i}": "value_{i:05d}_abcdefghijklmno",' for i in range(4000))
        big_json = (
            '{\n"conversationId":"cid-1",\n'
            + big_lines
            + '\n"toolCall":{"name":"run_command","args":{"CommandLine":"git status -sb"}}\n}'
        ).encode("utf-8")
        t0 = time.monotonic()
        proc_big = subprocess.run(
            ["/bin/sh", "-c", run_cmd],
            cwd=str(plugin_dir),
            input=big_json,
            capture_output=True,
            env=env,
            timeout=5,
        )
        elapsed = time.monotonic() - t0
        assert proc_big.returncode == 0
        assert json.loads(proc_big.stdout.decode("utf-8"))["decision"] == "allow"
        assert elapsed < 1.0, f"{fname} took too long on 194KB JSON: {elapsed:.2f}s"


def test_p1_7_snapshot_cache_etag_status_sig_and_head(tmp_path: Path, monkeypatch) -> None:
    import app.main as main_mod

    assert main_mod._accepts_encoding("gzip, deflate, br", "br") is True
    assert main_mod._accepts_encoding("br;q=0, gzip;q=0.8", "br") is False
    assert main_mod._accepts_encoding("br;q=0, gzip;q=0.8", "gzip") is True
    assert main_mod._accepts_encoding("gzip;q=0", "gzip") is False

    # Older revision must not overwrite newer revision
    cache = main_mod._RevisionSnapshotCache()
    dummy_req = type("Req", (), {"headers": {}})()
    r_new = cache.get_or_build(("k",), 10, dummy_req, lambda: {"v": 10})
    r_old = cache.get_or_build(("k",), 9, dummy_req, lambda: {"v": 9})
    assert json.loads(r_new.body) == {"v": 10}
    assert json.loads(r_old.body) == {"v": 10}

    # Same-length lan_ip change & ls_address change must invalidate ETag / cache
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cur_ip = ["192.168.1.10"]
    cur_ls = [
        {
            "ls_configured": True,
            "ls_address": "127.0.0.1:50001",
            "ls_reachable": True,
            "agentapi_bin": "agentapi",
            "agentapi_available": True,
            "error": "",
        }
    ]
    monkeypatch.setattr(main_mod, "detect_lan_ipv4", lambda force_refresh=False: cur_ip[0])
    app = create_app(cfg)

    async def _fake_ls_status(*, force: bool = False, ttl_seconds: float = 10.0):
        return dict(cur_ls[0])

    monkeypatch.setattr(app.state.bridge, "check_ls_status", _fake_ls_status)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        tok = client.post("/api/auth/pair", json={"pin": pin, "device_name": "P"}).json()["token"]
        h = {"X-AGY-Token": tok}

        b1 = client.get("/api/bootstrap", headers=h)
        assert b1.status_code == 200
        etag1 = b1.headers["etag"]

        cur_ip[0] = "192.168.2.10"  # Exact same byte length as 192.168.1.10
        b2 = client.get("/api/bootstrap", headers={**h, "If-None-Match": etag1})
        assert b2.status_code == 200
        assert b2.json()["system_status"]["lan_ip"] == "192.168.2.10"
        assert b2.headers["etag"] != etag1

        cur_ls[0] = {**cur_ls[0], "ls_address": "127.0.0.1:60002"}
        b3 = client.get("/api/bootstrap", headers={**h, "If-None-Match": b2.headers["etag"]})
        assert b3.status_code == 200
        assert b3.json()["system_status"]["desktop_bridge"]["ls_address"] == "127.0.0.1:60002"

        # HEAD / must not return 405
        head_resp = client.head("/")
        assert head_resp.status_code in (200, 304, 503)


def test_p1_8_watcher_dup_cb_rearm_dir_release_state_gen_and_queue_full(tmp_path: Path) -> None:
    from app.watchers import ConversationStreamHub

    watcher = KQueueWatcher()
    try:
        if watcher.active:
            f = tmp_path / "dup.txt"
            f.write_text("0\n", encoding="utf-8")
            hits: list[int] = []
            cb = lambda: hits.append(1)  # noqa: E731
            u1 = watcher.watch(f, cb)
            u2 = watcher.watch(f, cb)
            u1()
            assert watcher.is_watching(f) is True
            with f.open("a", encoding="utf-8") as fh:
                fh.write("1\n")
                fh.flush()
            deadline = time.monotonic() + 1.0
            while not hits and time.monotonic() < deadline:
                time.sleep(0.01)
            assert hits, "Unwatching first duplicate token killed second token"
            u2()
            assert watcher.is_watching(f) is False
            assert watcher.is_watching(tmp_path / "missing.txt") is False
    finally:
        watcher.close()

    async def _run() -> None:
        w = KQueueWatcher()
        brain = tmp_path / "brain"
        cid = "conv-w"
        logs = brain / cid / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        tp = logs / "transcript.jsonl"
        eng = TranscriptTailEngine(brain, max_entries=4)

        ls_started = asyncio.Event()
        ls_release = asyncio.Event()

        async def _slow_ls(_c: str, _s: str) -> str:
            ls_started.set()
            await ls_release.wait()
            return "RUN_STATE_IDLE"

        async def _subs(_c: str, discover_from_transcript: bool = False) -> list:
            return []

        hub = ConversationStreamHub(
            brain_dir=brain,
            watcher=w,
            read_steps_delta=lambda c, cur, sl, it: eng.get_steps(c, after_step=cur, limit=50, slim=sl, include_thinking=it),
            fetch_run_state=_slow_ls,
            apply_stop_override=lambda _c, s: s,
            collect_subagents=_subs,
            on_new_steps=lambda _c, _s: None,
        )
        sub, unsub = hub.subscribe(cid, after_step=-1)
        ch = hub._channels[cid]

        # Wait for in-flight LS check, then deliver fresh Hook RUNNING state
        await asyncio.wait_for(ls_started.wait(), timeout=2.0)
        if w.active:
            assert w.is_watching(logs) is True
        hub.notify_conversation_state(cid, "RUN_STATE_RUNNING")
        ls_release.set()
        frame = await asyncio.wait_for(sub.queue.get(), timeout=2.0)
        assert frame and '"run_state":"RUN_STATE_RUNNING"' in frame
        assert ch.run_state == "RUN_STATE_RUNNING"

        # Creating transcript.jsonl must arm file watch AND release directory watch
        tp.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>a</USER_REQUEST>"}) + "\n", encoding="utf-8")
        hub.notify_transcript_hint(cid)
        await asyncio.wait_for(sub.queue.get(), timeout=2.0)
        if w.active:
            assert w.is_watching(tp) is True
            assert w.is_watching(logs) is False

        # Unlink + delayed recreate: channel must re-arm file watch on next cycle
        tp.unlink()
        await asyncio.sleep(0.08)
        tp.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>b</USER_REQUEST>"}) + "\n", encoding="utf-8")
        ch._arm_watches()
        if w.active:
            assert w.is_watching(tp) is True

        # QueueFull marks subscriber closed and pushes None close-sentinel
        while not sub.queue.full():
            sub.queue.put_nowait("event: ping\ndata: {}\n\n")
        with tp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "overflow"}) + "\n")
            fh.flush()
        hub.notify_transcript_hint(cid)
        deadline = time.monotonic() + 2.0
        while not sub.closed and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert sub.closed is True
        sentinel = await asyncio.wait_for(sub.queue.get(), timeout=1.0)
        assert sentinel is None

        # Replacing channel: calling old unsub must NOT remove new channel
        sub2, unsub2 = hub.subscribe(cid, after_step=-1)
        ch2 = hub._channels[cid]
        unsub()
        assert hub._channels.get(cid) is ch2
        unsub2()
        await hub.shutdown()
        w.close()

    asyncio.run(_run())


def test_p1_9_store_rollback_dirty_live_sig_and_closed_read(tmp_path: Path) -> None:
    import sqlite3

    import pytest

    from app.indexer.store import ConversationIndexStore

    cfg = _make_settings(tmp_path)
    store = ConversationIndexStore(cfg)

    # journal_size_limit configured to 4 MiB
    with store._write_lock:
        jl = store._ensure_write_conn_locked().execute("PRAGMA journal_size_limit;").fetchone()[0]
    assert jl == 4194304

    # Seed conv with MyTitle & 10:10:00Z
    store.merge_live_conversations(
        [
            {
                "id": "c-sig",
                "metadata": {"projectId": "", "createTime": "2026-12-08T10:00:00Z"},
                "annotations": {"title": "MyTitle"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T10:10:00Z"},
            }
        ]
    )
    # Write transcript so sync_transcripts pops _conv_live_sig
    logs = cfg.brain_dir / "c-sig" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript.jsonl").write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>hi</USER_REQUEST>", "created_at": "2026-12-08T10:09:00Z"}) + "\n",
        encoding="utf-8",
    )
    store.sync_transcripts("c-sig")
    rev_after_sync = store.revision

    # Merge older timestamp + empty title must NOT corrupt _conv_live_sig or bump revision on next older ts
    store.merge_live_conversations(
        [
            {
                "id": "c-sig",
                "metadata": {"projectId": "", "createTime": "2026-12-08T10:00:00Z"},
                "annotations": {"title": ""},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T10:00:00Z"},
            }
        ]
    )
    assert store.revision == rev_after_sync
    assert store._conv_live_sig["c-sig"][2] == "MyTitle"
    assert store._conv_live_sig["c-sig"][6] == "2026-12-08T10:10:00Z"

    store.merge_live_conversations(
        [
            {
                "id": "c-sig",
                "metadata": {"projectId": "", "createTime": "2026-12-08T10:00:00Z"},
                "annotations": {"title": ""},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T10:05:00Z"},
            }
        ]
    )
    assert store.revision == rev_after_sync

    # Same-batch duplicate cid deduplicates sequentially against merged first item
    upserts_before = store.stats["conv_upserts"]
    store.merge_live_conversations(
        [
            {"id": "c-dup", "metadata": {"createTime": "2026-12-08T10:00:00Z"}, "annotations": {"title": "First"}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T10:00:00Z"}},
            {"id": "c-dup", "metadata": {"createTime": "2026-12-08T10:00:00Z"}, "annotations": {"title": ""}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T09:00:00Z"}},
        ]
    )
    assert store.stats["conv_upserts"] == upserts_before + 1
    assert store._conv_live_sig["c-dup"][2] == "First"

    # set_run_state on missing row (rowcount == 0) does not bump revision or pollute cache
    rev_before_miss = store.revision
    store.set_run_state("nonexistent-id", "RUN_STATE_RUNNING", touch_updated=True)
    assert store.revision == rev_before_miss
    assert "nonexistent-id" not in store._conv_live_sig

    # Rollback on commit must NOT mutate revision or _conv_live_sig
    from contextlib import contextmanager

    @contextmanager
    def _failing_tx():
        with store._write_lock:
            conn = store._ensure_write_conn_locked()
            try:
                yield conn
                raise sqlite3.OperationalError("simulated commit failure")
            except Exception:
                conn.rollback()
                raise

    orig_tx = store._write_tx
    store._write_tx = _failing_tx  # type: ignore[method-assign]
    rev_pre = store.revision
    sig_pre = store._conv_live_sig["c-sig"]
    try:
        with pytest.raises(sqlite3.OperationalError):
            store.set_run_state("c-sig", "RUN_STATE_RUNNING")
        assert store.revision == rev_pre
        assert store._conv_live_sig["c-sig"] == sig_pre
        with pytest.raises(sqlite3.OperationalError):
            store.update_conversation_annotations("c-sig", {"pinned": True})
        assert store.revision == rev_pre
        assert "c-sig" in store._conv_live_sig
    finally:
        store._write_tx = orig_tx  # type: ignore[method-assign]

    # Reading after close() must NOT reopen/leak persistent _write_conn
    store.close(checkpoint=True)
    assert store.open_connection_count() == 0
    assert store.get_conversation("c-sig") is not None
    assert store.open_connection_count() == 0


def test_p1_10_to_13_events_auth_config_and_upload_cancel(tmp_path: Path) -> None:
    import concurrent.futures
    import threading

    import pytest

    from app.attachments import save_uploaded_file
    from app.auth import AuthManager
    from app.events import EventHub

    # P1-10: out-of-order async notification saves cannot overwrite newer snapshot
    eh = EventHub(tmp_path / "notif.json")
    n1 = {"id": "n1", "read": False}
    n2 = {"id": "n2", "read": False}
    eh._notifications = [n1]
    seq1, p1 = eh._snapshot_notifications_locked()
    eh._notifications = [n2, n1]
    seq2, p2 = eh._snapshot_notifications_locked()
    eh._write_notifications_sync(seq2, p2)
    eh._write_notifications_sync(seq1, p1)
    saved = json.loads((tmp_path / "notif.json").read_text(encoding="utf-8"))
    assert [x["id"] for x in saved] == ["n2", "n1"]

    # P1-11: concurrent save_if_dirty writes only once & preserves mid-write _dirty
    auth = AuthManager(tmp_path / "auth.json")
    p_info = auth.get_active_pairing()
    d1 = auth.pair_device(pin=p_info["pin"], device_name="D1")
    p_info2 = auth.get_active_pairing()
    d2 = auth.pair_device(pin=p_info2["pin"], device_name="D2")
    auth._state["devices"][d1["device_id"]]["last_seen_at"] -= 120
    auth._state["devices"][d2["device_id"]]["last_seen_at"] -= 120
    auth.verify_token(d1["token"], defer_save=True)
    assert auth._dirty is True

    writes = 0
    orig_write = auth._write_payload_atomic
    injected = False

    def _counting_write(payload: str) -> None:
        nonlocal writes, injected
        writes += 1
        if not injected:
            injected = True
            time.sleep(0.03)
            # Device 2 verifies while write 1 is in progress
            auth.verify_token(d2["token"], defer_save=True)
        orig_write(payload)

    auth._write_payload_atomic = _counting_write  # type: ignore[method-assign]
    auth.save_if_dirty()
    assert auth._dirty is True  # NOT clobbered by finish of write 1!
    auth.save_if_dirty()
    assert auth._dirty is False
    disk = json.loads((tmp_path / "auth.json").read_text(encoding="utf-8"))
    assert disk["devices"][d2["device_id"]]["last_seen_at"] == auth._state["devices"][d2["device_id"]]["last_seen_at"]

    # 5 concurrent save_if_dirty calls trigger exactly 1 write
    writes = 0
    auth._dirty = True
    barrier = threading.Barrier(5)

    def _worker() -> None:
        barrier.wait()
        auth.save_if_dirty()

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(lambda _: _worker(), range(5)))
    assert writes == 1

    # P1-12: save_ls_credentials detects external modification on disk
    cfg = _make_settings(tmp_path / "cfg_case")
    cfg.save_ls_credentials("127.0.0.1:1111", "tokA")
    time.sleep(0.005)
    cfg.runtime_ls_path.write_text(json.dumps({"ls_address": "127.0.0.1:9999", "csrf_token": "tokZ"}), encoding="utf-8")
    cfg.save_ls_credentials("127.0.0.1:1111", "tokA")
    reloaded = json.loads(cfg.runtime_ls_path.read_text(encoding="utf-8"))
    assert reloaded["ls_address"] == "127.0.0.1:1111"

    # P1-13: asyncio.CancelledError during upload cleans .part file & empty directory
    class _CancellingUpload:
        filename = "big_video.mp4"
        content_type = "video/mp4"

        def __init__(self) -> None:
            self.calls = 0

        async def read(self, _n: int) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return b"chunk1"
            raise asyncio.CancelledError()

    async def _cancel_upload() -> None:
        with pytest.raises(asyncio.CancelledError):
            await save_uploaded_file(_CancellingUpload(), settings=cfg)  # type: ignore[arg-type]

    asyncio.run(_cancel_upload())
    assert list(cfg.fallback_inbox_dir.iterdir()) == []


def test_p1_14_last_list_was_complete_task_isolation(tmp_path: Path) -> None:
    from app.adapters.desktop_bridge import DesktopBridge

    cfg = _make_settings(tmp_path)
    bridge = DesktopBridge(cfg)

    async def _run() -> None:
        deep_mid = asyncio.Event()
        quick_done = asyncio.Event()

        async def _fake_call(_method: str, body: dict, timeout: float = 15.0) -> dict:
            if body.get("pageSize") == 50:
                if not body.get("pageToken"):
                    deep_mid.set()
                    await quick_done.wait()
                    return {"conversations": [{"id": "a"}], "nextPageToken": "p2"}
                return {"conversations": [{"id": "b"}], "nextPageToken": ""}
            # Quick sync (pageSize=20) hits truncated page 1 with nextPageToken non-empty
            return {"conversations": [{"id": "a"}], "nextPageToken": "more"}

        bridge._call_conversation_service = _fake_call  # type: ignore[method-assign]

        async def _deep() -> tuple[list, bool]:
            tok = bridge.begin_list_completeness_scope()
            try:
                items = await bridge.list_conversations_live(page_size=50, max_pages=5)
                return items, bridge.last_list_was_complete
            finally:
                bridge.end_list_completeness_scope(tok)

        async def _quick() -> tuple[list, bool]:
            await deep_mid.wait()
            tok = bridge.begin_list_completeness_scope()
            try:
                items = await bridge.list_conversations_live(page_size=20, max_pages=1)
                res = (items, bridge.last_list_was_complete)
            finally:
                bridge.end_list_completeness_scope(tok)
            quick_done.set()
            return res

        (d_items, d_complete), (q_items, q_complete) = await asyncio.gather(_deep(), _quick())
        assert isinstance(d_items, list) and len(d_items) == 2
        assert d_complete is True
        assert isinstance(q_items, list) and len(q_items) == 1
        assert q_complete is False

    asyncio.run(_run())


def test_verifier_get_gzip_q0_not_compressed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    # Seed enough conversations so /api/bootstrap response exceeds GZip minimum_size=500
    items = [
        {
            "id": f"conv-q0-{i}",
            "metadata": {"projectId": "", "createTime": f"2026-12-08T01:{i:02d}:00Z"},
            "annotations": {"title": f"Long conversation title number {i} for gzip threshold check"},
            "state": {
                "runState": "RUN_STATE_IDLE",
                "summary": f"Detailed summary padding payload {i} " * 4,
                "updateTime": f"2026-12-08T01:{i:02d}:00Z",
            },
        }
        for i in range(6)
    ]
    app.state.store.merge_live_conversations(items)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        tok = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]

        r_q0 = client.get(
            "/api/bootstrap",
            headers={"X-AGY-Token": tok, "Accept-Encoding": "br;q=0, gzip;q=0"},
        )
        assert r_q0.status_code == 200
        assert len(r_q0.content) > 500
        assert "content-encoding" not in {k.lower() for k in r_q0.headers.keys()}
        assert int(r_q0.headers["content-length"]) == len(r_q0.content)

        # Positive control: explicit gzip still returns compressed payload
        r_gz = client.get(
            "/api/bootstrap",
            headers={"X-AGY-Token": tok, "Accept-Encoding": "gzip"},
        )
        assert r_gz.status_code == 200
        assert r_gz.headers.get("content-encoding") == "gzip"

        # Static asset GET with br;q=0, gzip;q=0 must also stay uncompressed with exact Content-Length
        assets_dir = Path(__file__).resolve().parents[2] / "web" / "dist" / "assets"
        js_files = sorted(assets_dir.glob("index-*.js"))
        if js_files:
            js_file = js_files[0]
            raw_size = js_file.stat().st_size
            ra_q0 = client.get(
                f"/assets/{js_file.name}",
                headers={"Accept-Encoding": "br;q=0, gzip;q=0"},
            )
            assert ra_q0.status_code == 200
            assert "content-encoding" not in {k.lower() for k in ra_q0.headers.keys()}
            assert int(ra_q0.headers["content-length"]) == raw_size
            assert len(ra_q0.content) == raw_size


def test_verifier_iter_file_range_cancel_does_not_leak_fd(tmp_path: Path) -> None:
    from app.video_stream import _iter_file_range

    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"X" * (512 * 1024))

    def _count_open_fds() -> int:
        return len(os.listdir("/dev/fd"))

    async def _run() -> None:
        base_fds = _count_open_fds()
        for _ in range(5):
            agen = _iter_file_range(sample, 0, 512 * 1024, chunk_size=65536)
            first = await agen.__anext__()
            assert len(first) == 65536

            # Cancel the task performing aclose() synchronously — os.close(fd) must still run without awaiting
            close_task = asyncio.create_task(agen.aclose())
            close_task.cancel()
            try:
                await close_task
            except asyncio.CancelledError:
                # Even if close_task was cancelled before stepping, finish aclose directly
                await agen.aclose()

        # Also simulate an explicit double-cancel right during active yield/finally teardown
        opened_fds: list[int] = []
        closed_fds: list[int] = []
        real_open = os.open
        real_close = os.close
        agen2 = _iter_file_range(sample, 0, 512 * 1024, chunk_size=65536)
        try:
            os.open = lambda *a, **kw: (opened_fds.append(fd := real_open(*a, **kw)) or fd)  # type: ignore[assignment]
            os.close = lambda fd: (closed_fds.append(fd), real_close(fd))[1]  # type: ignore[assignment]
            _ = await agen2.__anext__()
            try:
                await agen2.athrow(asyncio.CancelledError())
            except (asyncio.CancelledError, StopAsyncIteration):
                pass
        finally:
            os.open = real_open  # type: ignore[assignment]
            os.close = real_close  # type: ignore[assignment]

        assert len(opened_fds) == 1
        assert closed_fds == opened_fds
        assert _count_open_fds() <= base_fds

    asyncio.run(_run())


def test_settings_replace_data_dir_rebinds_default_production_paths(tmp_path: Path) -> None:
    import dataclasses
    from app.config import SERVER_ROOT, load_settings

    # Ensure load_settings uses the default SERVER_ROOT/data root for this check
    old = os.environ.pop("AGY_MOBILE_DATA_DIR", None)
    try:
        base = load_settings()
    finally:
        if old is not None:
            os.environ["AGY_MOBILE_DATA_DIR"] = old

    assert base.data_dir == SERVER_ROOT / "data"
    isolated = tmp_path / "isolated_data"
    app_dir = tmp_path / "app"
    cfg_dir = tmp_path / "cfg"
    replaced = dataclasses.replace(
        base,
        data_dir=isolated,
        antigravity_app_data_dir=app_dir,
        antigravity_config_dir=cfg_dir,
    )
    assert replaced.db_path == isolated / "index.db"
    assert replaced.auth_path == isolated / "auth.json"
    assert replaced.runtime_ls_path == isolated / "runtime_ls.json"
    assert replaced.fallback_inbox_dir == isolated / "mobile-inbox"
    assert replaced.thumbs_dir == isolated / "thumbs"
    assert replaced.brain_dir == app_dir / "brain"
    assert replaced.projects_dir == cfg_dir / "projects"

    # Explicit non-default db_path must still be respected
    custom_db = tmp_path / "custom.db"
    custom = dataclasses.replace(base, data_dir=isolated, db_path=custom_db)
    assert custom.db_path == custom_db


def test_store_detects_external_db_delete_via_data_version(tmp_path: Path) -> None:
    import sqlite3
    from app.indexer.store import ConversationIndexStore

    cfg = _make_settings(tmp_path)
    store = ConversationIndexStore(cfg)
    try:
        items = [
            {
                "id": "conv-ext-1",
                "metadata": {"createTime": "2026-12-08T01:00:00Z"},
                "annotations": {"title": "Alpha"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T02:00:00Z"},
            },
            {
                "id": "conv-ext-2",
                "metadata": {"createTime": "2026-12-08T01:00:00Z"},
                "annotations": {"title": "Beta"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T02:00:00Z"},
            },
        ]
        store.merge_live_conversations(items, {})
        rev_before = store.revision
        # Re-merging unchanged items skips both
        skips_before = store.stats["conv_upsert_skips"]
        store.merge_live_conversations(items, {})
        assert store.stats["conv_upsert_skips"] == skips_before + 2
        assert store.stats["external_db_reloads"] == 0

        # Simulate another process wiping one row from index.db
        ext = sqlite3.connect(str(cfg.db_path), timeout=5.0)
        ext.execute("DELETE FROM conversations WHERE id = 'conv-ext-1'")
        ext.commit()
        ext.close()

        # Next merge with identical live payload MUST detect external write and restore row
        store.merge_live_conversations(items, {})
        assert store.stats["external_db_reloads"] == 1
        assert store.revision > rev_before
        assert store.get_conversation("conv-ext-1") is not None
        assert store.get_conversation("conv-ext-2") is not None
    finally:
        store.close()


def test_transient_ls_timeout_skips_orphan_brain_import_and_reports_incomplete(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from app.main import create_app

    cfg = _make_settings(tmp_path)
    cfg.save_ls_credentials("127.0.0.1:59999", "dummy-csrf-token")

    # Seed one authorized main conversation and one unindexed orphan subagent folder in brain/
    orphan_logs = cfg.brain_dir / "orphan-subagent-999" / ".system_generated" / "logs"
    orphan_logs.mkdir(parents=True)
    (orphan_logs / "transcript.jsonl").write_text(
        '{"step_index":0,"type":"USER_INPUT","content":"subagent task"}\n',
        encoding="utf-8",
    )
    main_logs = cfg.brain_dir / "main-conv-1" / ".system_generated" / "logs"
    main_logs.mkdir(parents=True)
    (main_logs / "transcript.jsonl").write_text(
        '{"step_index":0,"type":"USER_INPUT","content":"real user prompt"}\n',
        encoding="utf-8",
    )

    app = create_app(cfg)
    app.state.store.merge_live_conversations(
        [
            {
                "id": "main-conv-1",
                "metadata": {"createTime": "2026-12-08T01:00:00Z"},
                "annotations": {"title": "Main"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T02:00:00Z"},
            }
        ],
        {},
    )
    assert app.state.store.has_any_conversations() is True

    async def failing_list(*_a, **_kw):
        raise TimeoutError("transient LS reload timeout")

    app.state.bridge.list_conversations_live = failing_list
    pin = app.state.auth.get_active_pairing()["pin"]
    tok = app.state.auth.pair_device(pin=pin, device_name="test-client")["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        r_quick = client.post("/api/system/sync", headers=headers)
        assert r_quick.status_code == 200
        assert "timeout" in r_quick.json()["ls_error"]
        assert app.state.store.get_conversation("orphan-subagent-999") is None
        assert app.state.store.get_conversation("main-conv-1") is not None

        r_deep = client.post("/api/system/sync?deep=true", headers=headers)
        assert r_deep.status_code == 200
        body = r_deep.json()
        assert body["complete"] is False
        assert "timeout" in body["ls_error"]
        assert app.state.store.get_conversation("orphan-subagent-999") is None

        # Once LS recovers with a full list, deep_sync reports complete=True
        async def ok_list(*_a, **_kw):
            app.state.bridge.last_list_was_complete = True
            return [
                {
                    "id": "main-conv-1",
                    "metadata": {"createTime": "2026-12-08T01:00:00Z"},
                    "annotations": {"title": "Main"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-08T02:00:00Z"},
                }
            ]

        app.state.bridge.list_conversations_live = ok_list
        r_ok = client.post("/api/system/sync?deep=true", headers=headers)
        assert r_ok.status_code == 200
        assert r_ok.json()["complete"] is True
        assert r_ok.json()["ls_error"] == ""
        assert app.state.store.get_conversation("orphan-subagent-999") is None
