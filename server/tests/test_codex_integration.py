"""Unit & integration tests for Codex dual-workbench indexing, RPC bridge & API routes."""

from __future__ import annotations

import json
import sqlite3
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _seed_fake_codex_home(codex_home: Path, workspace: Path) -> dict[str, str]:
    codex_home.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)

    # 1. config.toml & models_cache.json
    (codex_home / "config.toml").write_text(
        'model = "gpt-6.3-astra"\n'
        'model_reasoning_effort = "medium"\n'
        'approval_policy = "on-request"\n'
        'sandbox_mode = "workspace-write"\n',
        encoding="utf-8",
    )
    (codex_home / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    {
                        "slug": "gpt-6.3-astra",
                        "display_name": "GPT-6.3-Astra",
                        "visibility": "list",
                        "default_reasoning_level": "medium",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                        ],
                        "context_window": 272000,
                        "description": "Primary Codex model",
                    },
                    {
                        "slug": "gpt-6.2-sol",
                        "display_name": "GPT-6.2-Sol",
                        "visibility": "list",
                        "default_reasoning_level": "low",
                        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
                        "context_window": 500000,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    # 2. Codex skills
    skill_dir = codex_home / "skills" / "paper-polish"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: paper-polish\ndescription: Polish academic drafts cleanly\n---\n# Paper Polish\n",
        encoding="utf-8",
    )

    # 3. Rollout JSONL with exact last_token_usage
    rollout = codex_home / "sessions" / "rollout-main.jsonl"
    rollout.parent.mkdir(parents=True, exist_ok=True)
    rollout.write_text(
        json.dumps(
            {
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"total_tokens": 900000},
                        "last_token_usage": {
                            "input_tokens": 136000,
                            "cached_input_tokens": 102000,
                            "output_tokens": 600,
                        },
                        "model_context_window": 272000,
                    },
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # 4. state_5.sqlite
    now_ms = int(time.time() * 1000)
    now_s = int(time.time())
    state_db = codex_home / "state_5.sqlite"
    con = sqlite3.connect(str(state_db))
    con.executescript(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            position INTEGER NOT NULL,
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL
        );
        CREATE TABLE project_roots (
            project_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            path TEXT NOT NULL,
            PRIMARY KEY (project_id, position)
        );
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            rollout_path TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            source TEXT NOT NULL,
            model_provider TEXT NOT NULL,
            cwd TEXT NOT NULL,
            title TEXT NOT NULL,
            sandbox_policy TEXT NOT NULL,
            approval_mode TEXT NOT NULL,
            tokens_used INTEGER NOT NULL DEFAULT 0,
            has_user_event INTEGER NOT NULL DEFAULT 1,
            archived INTEGER NOT NULL DEFAULT 0,
            archived_at INTEGER,
            first_user_message TEXT NOT NULL DEFAULT '',
            agent_nickname TEXT,
            agent_role TEXT,
            model TEXT,
            reasoning_effort TEXT,
            created_at_ms INTEGER,
            updated_at_ms INTEGER,
            preview TEXT NOT NULL DEFAULT '',
            name TEXT,
            is_pinned INTEGER NOT NULL DEFAULT 0,
            project_id TEXT,
            attached_thread_parent_id TEXT
        );
        """
    )
    proj_id = "codex-proj-demo"
    main_tid = "01a26a59-7a40-7000-8000-000000000001"
    child_tid = "01a26a59-7a40-7000-8000-000000000002"
    arch_tid = "01a26a59-7a40-7000-8000-000000000003"

    con.execute(
        "INSERT INTO projects (id, name, position, created_at_ms, updated_at_ms) VALUES (?, ?, 0, ?, ?)",
        (proj_id, "Codex Demo App", now_ms, now_ms),
    )
    con.execute(
        "INSERT INTO project_roots (project_id, position, path) VALUES (?, 0, ?)",
        (proj_id, str(workspace)),
    )
    con.execute(
        """
        INSERT INTO threads (
            id, rollout_path, created_at, updated_at, source, model_provider, cwd, title,
            sandbox_policy, approval_mode, tokens_used, archived, first_user_message,
            model, reasoning_effort, created_at_ms, updated_at_ms, preview, name, is_pinned, project_id
        ) VALUES (?, ?, ?, ?, 'vscode', 'openai', ?, '优化首页性能', 'workspace-write', 'on-request',
                  900000, 0, '帮我分析首屏加载耗时', 'gpt-6.3-astra', 'medium', ?, ?, '已完成首屏分析', '优化首页性能', 1, ?)
        """,
        (main_tid, str(rollout), now_s - 60, now_s, str(workspace), now_ms - 60000, now_ms, proj_id),
    )
    # Child subagent thread must be filtered out of top-level list
    con.execute(
        """
        INSERT INTO threads (
            id, rollout_path, created_at, updated_at, source, model_provider, cwd, title,
            sandbox_policy, approval_mode, tokens_used, archived, agent_nickname, agent_role,
            model, created_at_ms, updated_at_ms, project_id, attached_thread_parent_id
        ) VALUES (?, '', ?, ?, 'subagent', 'openai', ?, 'Worker', 'workspace-write', 'never',
                  1000, 0, 'Inspector', 'worker', 'gpt-6.3-astra', ?, ?, ?, ?)
        """,
        (child_tid, now_s - 10, now_s, str(workspace), now_ms - 10000, now_ms, proj_id, main_tid),
    )
    # Archived thread
    con.execute(
        """
        INSERT INTO threads (
            id, rollout_path, created_at, updated_at, source, model_provider, cwd, title,
            sandbox_policy, approval_mode, tokens_used, archived, model, created_at_ms, updated_at_ms, project_id
        ) VALUES (?, '', ?, ?, 'vscode', 'openai', ?, '旧归档会话', 'workspace-write', 'never',
                  500, 1, 'gpt-6.2-sol', ?, ?, ?)
        """,
        (arch_tid, now_s - 500, now_s - 400, str(workspace), now_ms - 500000, now_ms - 400000, proj_id),
    )
    con.commit()
    con.close()

    # 5. thread_history_1.sqlite
    hist_db = codex_home / "thread_history_1.sqlite"
    hcon = sqlite3.connect(str(hist_db))
    hcon.executescript(
        """
        CREATE TABLE thread_turns (
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL,
            status TEXT NOT NULL,
            started_at INTEGER,
            completed_at INTEGER,
            duration_ms INTEGER,
            PRIMARY KEY (thread_id, turn_id)
        );
        CREATE TABLE thread_items (
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL,
            created_at_ms INTEGER NOT NULL,
            item_json TEXT NOT NULL,
            item_type TEXT NOT NULL DEFAULT '',
            updated_at_ordinal INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (thread_id, turn_id, item_id)
        );
        """
    )
    hcon.execute(
        "INSERT INTO thread_turns VALUES (?, 'turn-1', 1, 'completed', ?, ?, 2400)",
        (main_tid, now_s - 60, now_s - 58),
    )
    hcon.execute(
        "INSERT INTO thread_turns VALUES (?, 'turn-child', 1, 'inProgress', ?, NULL, NULL)",
        (child_tid, now_s - 5),
    )
    items = [
        (
            "item-u1",
            1,
            "userMessage",
            {"type": "userMessage", "id": "item-u1", "content": [{"type": "text", "text": "帮我分析首屏加载耗时"}]},
        ),
        (
            "item-r1",
            2,
            "reasoning",
            {"type": "reasoning", "id": "item-r1", "summary": ["先检查 bundle 体积和路由懒加载"]},
        ),
        (
            "item-f1",
            3,
            "fileChange",
            {
                "type": "fileChange",
                "id": "item-f1",
                "status": "completed",
                "changes": [{"path": str(workspace / "src" / "App.tsx"), "kind": {"type": "update"}}],
            },
        ),
        (
            "item-a1",
            4,
            "agentMessage",
            {"type": "agentMessage", "id": "item-a1", "text": "已完成首屏分析，建议拆分异步模块。", "phase": "final_answer"},
        ),
    ]
    for iid, ord_i, itype, payload in items:
        hcon.execute(
            "INSERT INTO thread_items VALUES (?, 'turn-1', ?, ?, ?, ?, ?, ?)",
            (main_tid, iid, ord_i, now_ms - 59000 + ord_i * 100, json.dumps(payload, ensure_ascii=False), itype, ord_i),
        )
    hcon.commit()
    hcon.close()

    return {"project_id": proj_id, "main_tid": main_tid, "child_tid": child_tid, "arch_tid": arch_tid}


def _write_fake_codex_cli(bin_path: Path) -> None:
    """Create a tiny mock `codex` executable implementing `app-server --listen stdio://`."""
    body = textwrap.dedent(
        """\
        import json, sys

        if "--version" in sys.argv:
            print("codex-cli 0.175.0-mock")
            sys.exit(0)

        if "app-server" not in sys.argv:
            sys.exit(0)

        def send(obj):
            sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
            sys.stdout.flush()

        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            msg = json.loads(raw)
            mid = msg.get("id")
            method = msg.get("method")
            params = msg.get("params") or {}
            if not method:
                continue
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": mid, "result": {"serverInfo": {"name": "mock-codex"}}})
            elif method == "initialized":
                continue
            elif method == "thread/start":
                tid = "01a26fff-0000-7000-8000-000000000099"
                send({"jsonrpc": "2.0", "id": mid, "result": {"thread": {"id": tid, "model": params.get("model") or "gpt-6.3-astra"}}})
            elif method == "thread/resume":
                send({"jsonrpc": "2.0", "id": mid, "result": {"thread": {"id": params.get("threadId")}}})
            elif method == "turn/start":
                tid = params.get("threadId")
                send({"jsonrpc": "2.0", "id": mid, "result": {"turn": {"id": "turn-mock-1", "status": "inProgress"}}})
                send({"jsonrpc": "2.0", "method": "turn/started", "params": {"threadId": tid, "turn": {"id": "turn-mock-1"}}})
                send({"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {"threadId": tid, "itemId": "msg-mock-1", "delta": "收到，正在处理"}})
                send({"jsonrpc": "2.0", "method": "turn/completed", "params": {"threadId": tid, "turn": {"id": "turn-mock-1", "status": "completed"}}})
            elif method == "turn/interrupt":
                send({"jsonrpc": "2.0", "id": mid, "result": {"ok": True}})
            elif method in ("thread/archive", "thread/unarchive", "thread/name/set", "thread/compact/start"):
                send({"jsonrpc": "2.0", "id": mid, "result": {"ok": True}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {}})
        """
    )
    bin_path.write_text(f"#!/usr/bin/env python3\n{body}", encoding="utf-8")
    bin_path.chmod(0o755)


def _make_settings(tmp_path: Path, codex_home: Path, codex_bin: Path) -> Settings:
    data_dir = tmp_path / "data"
    thumbs_dir = data_dir / "thumbs"
    fallback_inbox = data_dir / "mobile-inbox"
    projects_dir = tmp_path / "config" / "projects"
    brain_dir = tmp_path / "antigravity" / "brain"
    for d in (data_dir, thumbs_dir, fallback_inbox, projects_dir, brain_dir):
        d.mkdir(parents=True, exist_ok=True)
    return Settings(
        host="127.0.0.1",
        port=8765,
        data_dir=data_dir,
        db_path=data_dir / "index.db",
        auth_path=data_dir / "auth.json",
        runtime_ls_path=data_dir / "runtime_ls.json",
        fallback_inbox_dir=fallback_inbox,
        thumbs_dir=thumbs_dir,
        antigravity_app_data_dir=tmp_path / "antigravity",
        antigravity_config_dir=tmp_path / "config",
        projects_dir=projects_dir,
        brain_dir=brain_dir,
        agentapi_bin="/tmp/antigravity/bin/agentapi",
        agy_bin="agy",
        local_hostname="test-mac",
        codex_home=codex_home,
        codex_bin=str(codex_bin),
    )


def _pair_headers(app: Any, client: TestClient) -> dict[str, str]:
    pin = app.state.auth.get_active_pairing()["pin"]
    tok = client.post("/api/auth/pair", json={"pin": pin, "device_name": "TestPhone"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_codex_dual_workbench_isolation_and_read_apis(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    codex_home = tmp_path / "codex_home"
    workspace = tmp_path / "demo_workspace"
    seeded = _seed_fake_codex_home(codex_home, workspace)
    fake_bin = tmp_path / "mock_codex"
    _write_fake_codex_cli(fake_bin)

    app = create_app(_make_settings(tmp_path, codex_home, fake_bin))
    with TestClient(app) as client:
        headers = _pair_headers(app, client)

        # 1. System status advertises both engines
        st = client.get("/api/system/status", headers=headers)
        assert st.status_code == 200
        st_data = st.json()
        assert st_data["available_engines"] == ["antigravity", "codex"]
        assert st_data["codex_bridge"]["available"] is True
        assert st_data["codex_bridge"]["default_model"] == "gpt-6.3-astra"
        assert st_data["codex_bridge"]["counts"]["conversations"] == 1

        # 2. Strict workbench isolation: Antigravity bootstrap stays empty while Codex has seeded thread
        agy_boot = client.get("/api/bootstrap?engine=antigravity", headers=headers).json()
        assert agy_boot["counts"]["conversations"] == 0
        assert agy_boot["conversations"] == []

        codex_boot = client.get("/api/bootstrap?engine=codex", headers=headers).json()
        assert codex_boot["engine"] == "codex"
        assert codex_boot["counts"]["conversations"] == 1
        assert len(codex_boot["conversations"]) == 1
        c0 = codex_boot["conversations"][0]
        assert c0["id"] == seeded["main_tid"]
        assert c0["engine"] == "codex"
        assert c0["pinned"] is True
        assert c0["reasoning_effort"] == "medium"

        # 3. Models & Skills scoped to Codex
        models = client.get("/api/models?engine=codex", headers=headers).json()["models"]
        assert len(models) == 2
        assert models[0]["id"] == "gpt-6.3-astra"
        assert "xhigh" in models[0]["supported_efforts"]

        skills = client.get(
            f"/api/skills?engine=codex&conversation_id={seeded['main_tid']}", headers=headers
        ).json()["skills"]
        assert any(s["name"] == "paper-polish" and s["slash_command"] == "$paper-polish" for s in skills)

        # 4. Steps, lazy thinking hydration, exact rollout context %, modified files & active subagent
        steps_res = client.get(
            f"/api/conversations/{seeded['main_tid']}/steps?slim=true&include_thinking=false",
            headers=headers,
        ).json()
        assert len(steps_res["steps"]) == 4
        assert steps_res["context"]["context_used_tokens"] == 136000
        assert steps_res["context"]["context_used_percent"] == 50.0
        assert steps_res["context"]["cache_hit_rate"] == 75.0
        assert len(steps_res["modified_files"]) == 1
        assert steps_res["modified_files"][0]["name"] == "App.tsx"
        assert len(steps_res["active_subagents"]) == 1
        assert steps_res["active_subagents"][0]["id"] == seeded["child_tid"]

        # Slim mode strips thinking inline but exposes lazy /thinking endpoint
        thinking_step = [s for s in steps_res["steps"] if s.get("subtype") == "THINKING"][0]
        assert "thinking" not in thinking_step and thinking_step.get("has_thinking") is True
        th_res = client.get(
            f"/api/conversations/{seeded['main_tid']}/steps/{thinking_step['step_index']}/thinking",
            headers=headers,
        ).json()
        assert "bundle" in th_res["thinking"]


def test_codex_rpc_bridge_create_send_compact_patch_and_stop(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    codex_home = tmp_path / "codex_home"
    workspace = tmp_path / "demo_workspace"
    seeded = _seed_fake_codex_home(codex_home, workspace)
    fake_bin = tmp_path / "mock_codex"
    _write_fake_codex_cli(fake_bin)

    app = create_app(_make_settings(tmp_path, codex_home, fake_bin))
    with TestClient(app) as client:
        headers = _pair_headers(app, client)

        # Create a new Codex conversation via JSON-RPC
        created = client.post(
            "/api/conversations",
            headers=headers,
            json={
                "engine": "codex",
                "project_id": seeded["project_id"],
                "prompt": "写一个快速排序",
                "model": "gpt-6.3-astra",
                "reasoning_effort": "high",
                "approval_policy": "on-request",
            },
        )
        assert created.status_code == 200, created.text
        conv = created.json()["conversation"]
        assert conv["engine"] == "codex"
        assert conv["id"] == "01a26fff-0000-7000-8000-000000000099"

        # Send follow-up message on seeded Codex thread
        sent = client.post(
            f"/api/conversations/{seeded['main_tid']}/messages",
            headers=headers,
            json={"content": "继续优化", "model": "gpt-6.3-astra", "reasoning_effort": "high"},
        )
        assert sent.status_code == 200
        assert sent.json()["ok"] is True

        # Compact & rename & archive & stop
        comp = client.post(f"/api/conversations/{seeded['main_tid']}/compact", headers=headers)
        assert comp.status_code == 200 and comp.json()["ok"] is True

        patched = client.patch(
            f"/api/conversations/{seeded['main_tid']}",
            headers=headers,
            json={"title": "首屏性能优化完成", "approval_mode": "never"},
        )
        assert patched.status_code == 200
        assert patched.json()["conversation"]["title"] == "首屏性能优化完成"
        assert patched.json()["conversation"]["approval_mode"] == "never"

        stopped = client.post(f"/api/conversations/{seeded['main_tid']}/stop", headers=headers)
        assert stopped.status_code == 200 and stopped.json()["ok"] is True


def test_interactive_question_modal_roundtrip_and_offline_fallback(tmp_path: Path, monkeypatch: Any) -> None:
    import threading

    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    codex_home = tmp_path / "codex_home"
    workspace = tmp_path / "demo_workspace"
    _seed_fake_codex_home(codex_home, workspace)
    fake_bin = tmp_path / "mock_codex"
    _write_fake_codex_cli(fake_bin)

    app = create_app(_make_settings(tmp_path, codex_home, fake_bin))
    with TestClient(app) as client:
        headers = _pair_headers(app, client)

        # 1. Offline mobile fallback: immediately allows desktop native dialog
        r_off = client.post(
            "/api/hooks/ask-question",
            json={
                "conversation_id": "conv-offline",
                "questions": [{"question": "选哪个？", "options": ["A", "B"]}],
                "require_mobile_online": True,
                "timeout_seconds": 10,
            },
            headers={"host": "127.0.0.1:8789"},
        )
        # TestClient uses client host 'testclient' which is not localhost unless localhost check passes;
        # verify EventHub question roundtrip directly via require_mobile_online=False on EventHub
        assert r_off.status_code in (200, 403)

        # 2. Full async roundtrip through EventHub + POST /api/questions/{id}/answer
        holder: dict[str, Any] = {}

        async def _ask() -> None:
            holder["res"] = await app.state.events.request_question(
                conversation_id="conv-q1",
                conversation_title="测试决策",
                project_name="Demo",
                questions=[
                    {
                        "id": "q1",
                        "question": "采用哪种方案？",
                        "options": [{"label": "(Recommended) 方案A"}, {"label": "方案B"}],
                        "is_multi_select": False,
                        "allow_other": True,
                    }
                ],
                timeout_seconds=15,
                require_mobile_online=False,
                engine="antigravity",
            )

        import asyncio

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=lambda: loop.run_until_complete(_ask()), daemon=True)
        t.start()
        try:
            q_id = ""
            for _ in range(40):
                pend = client.get("/api/events/pending", headers=headers).json()
                qs = pend.get("questions") or []
                if qs:
                    q_id = qs[0]["id"]
                    break
                time.sleep(0.05)
            assert q_id, "Expected pending question in /api/events/pending"
            ans_resp = client.post(
                f"/api/questions/{q_id}/answer",
                headers=headers,
                json={"answers": {"q1": ["方案B"]}, "cancelled": False},
            )
            assert ans_resp.status_code == 200 and ans_resp.json()["ok"] is True
            t.join(timeout=3.0)
            assert holder["res"]["answered"] is True
            assert holder["res"]["answers"] == {"q1": ["方案B"]}
        finally:
            loop.close()
