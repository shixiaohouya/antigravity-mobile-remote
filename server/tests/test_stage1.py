"""Stage 1 automated unit & API tests for Antigravity Mobile Bridge."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.attachments import build_prompt_with_attachments, sanitize_filename
from app.auth import AuthManager
from app.config import Settings
from app.indexer.transcript_parser import (
    compute_context_metrics,
    extract_clean_user_text,
    extract_live_activity,
    extract_modified_files,
    hydrate_full_rows,
    normalize_step,
    strip_mobile_echo_block,
)
from app.main import create_app


def _make_test_settings(tmp_path: Path) -> Settings:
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
    )


def test_context_metrics_matches_reference_math() -> None:
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\n你好\n</USER_REQUEST>"},
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "model": "gemini-4-neon-medium",
            "input_tokens": 20000,
            "cache_read_tokens": 130000,
            "output_tokens": 500,
        },
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "model": "gemini-4-neon-medium",
            "input_tokens": 2889,
            "cache_read_tokens": 165482,
            "output_tokens": 72,
        },
    ]
    ctx = compute_context_metrics(rows)
    assert ctx["context_used_tokens"] == 168371
    assert ctx["context_limit_tokens"] == 512000
    assert ctx["context_used_percent"] == 32.9
    assert ctx["cache_hit_rate"] == 98.3
    assert ctx["cache_read_tokens"] == 165482
    assert ctx["last_input_tokens"] == 2889
    assert ctx["last_output_tokens"] == 72
    assert ctx["cumulative_total_tokens"] == (20000 + 130000 + 500) + (2889 + 165482 + 72)
    assert ctx["model_calls"] == 2
    assert ctx["user_turns"] == 1


def test_clean_user_text_and_modified_files_and_hydration(tmp_path: Path) -> None:
    raw = (
        "<USER_REQUEST>\n帮我修改代码\n</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\nThe user has uploaded 1 image(s):\n"
        "- /tmp/demo.png\n</ADDITIONAL_METADATA>"
    )
    text, media = extract_clean_user_text(raw)
    assert text == "帮我修改代码"
    assert media == ["/tmp/demo.png"]

    rows = [
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-02T06:00:00Z",
            "tool_calls": [
                {"name": "write_file", "args": {"Path": '"/tmp/demo-agy-app/a.py"'}},
                {"name": "edit_file", "args": {"Path": '"/tmp/demo-agy-app/a.py"'}},
            ],
        }
    ]
    mods = extract_modified_files(rows)
    assert len(mods) == 1
    assert mods[0]["path"] == "/tmp/demo-agy-app/a.py"
    assert mods[0]["edit_count"] == 2

    compact = tmp_path / "transcript.jsonl"
    full = tmp_path / "transcript_full.jsonl"
    compact.write_text(
        json.dumps({"step_index": 5, "type": "GENERIC", "content": "short...", "truncated_fields": ["content"]}) + "\n",
        encoding="utf-8",
    )
    full.write_text(
        json.dumps({"step_index": 5, "type": "GENERIC", "content": "FULL CONTENT HERE"}) + "\n",
        encoding="utf-8",
    )
    hydrated = hydrate_full_rows(
        [{"step_index": 5, "type": "GENERIC", "content": "short...", "truncated_fields": ["content"]}],
        compact,
    )
    assert hydrated[0]["content"] == "FULL CONTENT HERE"


def test_sanitize_and_auth_and_api_end_to_end(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    assert sanitize_filename("../../微信截图 2026.png") == "微信截图 2026.png"

    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "workspace_demo"
    proj_dir.mkdir()
    (cfg.projects_dir / "proj-1.json").write_text(
        json.dumps(
            {
                "id": "proj-1",
                "name": "测试项目",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    logs_dir = cfg.brain_dir / "conv-1" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": "2026-12-02T06:00:00Z", "content": "<USER_REQUEST>\n第一句话\n</USER_REQUEST>"}),
                json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-12-02T06:00:02Z", "model": "gemini-4-neon-xhigh", "input_tokens": 1200, "cache_read_tokens": 48800, "output_tokens": 300, "content": "好的，收到！"}),
            ]
        ) + "\n",
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        # Unauthenticated request must return 401
        assert client.get("/api/conversations").status_code == 401

        # Pair with PIN
        auth: AuthManager = app.state.auth
        pin = auth.get_active_pairing()["pin"]
        pair_resp = client.post("/api/auth/pair", json={"pin": pin, "device_name": "我的 iPhone"})
        assert pair_resp.status_code == 200
        token = pair_resp.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Verify projects and conversations
        p_resp = client.get("/api/projects", headers=headers)
        assert p_resp.status_code == 200
        assert p_resp.json()["projects"][0]["name"] == "测试项目"

        c_resp = client.get("/api/conversations", headers=headers)
        assert c_resp.status_code == 200
        convs = c_resp.json()["conversations"]
        assert len(convs) == 1
        assert convs[0]["title"] == "第一句话"
        assert convs[0]["context"]["context_used_tokens"] == 50000
        assert convs[0]["context"]["cache_hit_rate"] == 97.6

        # Incremental step sync
        s1 = client.get("/api/conversations/conv-1/steps?after_step=-1", headers=headers).json()
        assert len(s1["steps"]) == 2
        assert s1["latest_step_index"] == 1
        s2 = client.get("/api/conversations/conv-1/steps?after_step=1", headers=headers).json()
        assert s2["steps"] == []

        # Upload real PNG image into project .mobile-inbox/
        img_buf = io.BytesIO()
        Image.new("RGB", (320, 180), color=(34, 120, 96)).save(img_buf, format="PNG")
        img_buf.seek(0)
        up = client.post(
            "/api/attachments/upload",
            headers=headers,
            data={"project_id": "proj-1", "conversation_id": "conv-1"},
            files={"files": ("微信测试图.png", img_buf.getvalue(), "image/png")},
        )
        assert up.status_code == 200
        att = up.json()["attachments"][0]
        assert att["has_thumb"] is True
        assert ".mobile-inbox" in att["stored_path"]
        assert Path(att["stored_path"]).exists()

        # Thumbnail and raw fetch work
        assert client.get(att["thumb_url"], headers=headers).status_code == 200
        assert client.get(att["raw_url"], headers=headers).status_code == 200

        # Prompt builder includes path
        prompt = build_prompt_with_attachments("请帮我看下截图", [att])
        assert att["stored_path"] in prompt
        assert "read_file" in prompt

        # Revoke all tokens invalidates access immediately
        assert client.post("/api/auth/revoke-all", headers=headers).status_code == 200
        assert client.get("/api/conversations", headers=headers).status_code == 401


def test_mobile_followup_system_message_parsed_as_user_step() -> None:
    raw_row = {
        "step_index": 4,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-02T06:33:05Z",
        "content": (
            "The following is a <SYSTEM_MESSAGE>...\n\n<SYSTEM_MESSAGE>\n"
            "[Message] timestamp=2026-12-02T06:33:05Z sender=abc priority=MESSAGE_PRIORITY_HIGH "
            "content=[来自手机端]\n帮我把第三段再精简一下\n</SYSTEM_MESSAGE>"
        ),
    }
    step = normalize_step(raw_row)
    assert step is not None
    assert step["kind"] == "user"
    assert step["origin"] == "mobile"
    assert step["content"] == "帮我把第三段再精简一下"

    ctx = compute_context_metrics([raw_row])
    assert ctx["user_turns"] == 1

    # Unrelated task completion SYSTEM_MESSAGE stays hidden
    task_row = {
        "step_index": 5,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-02T06:33:10Z",
        "content": "<SYSTEM_MESSAGE>\n[Message] sender=abc/task-1 content=Task finished\n</SYSTEM_MESSAGE>",
    }
    assert normalize_step(task_row) is None

    # Mobile image-only attachment strips machine preamble cleanly (WeChat pure-image mode)
    img_row = {
        "step_index": 6,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-02T10:04:54Z",
        "content": (
            "<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-02T10:04:54Z sender=abc priority=MESSAGE_PRIORITY_HIGH "
            "content=[来自手机端]\n[手机端附件投喂：共 1 个文件，请先调用 read_file 查看以下本地绝对路径中的文件内容]\n"
            "1. image.png (image/png): /tmp/demo-agy-app/.mobile-inbox/x/image.png\n\n"
            "屏幕会偏，得锁定一下\n</SYSTEM_MESSAGE>"
        ),
    }
    img_step = normalize_step(img_row)
    assert img_step is not None
    assert img_step["content"] == "屏幕会偏，得锁定一下"
    assert len(img_step["attachments"]) == 1
    assert img_step["attachments"][0]["is_image"] is True
    assert img_step["attachments"][0]["filename"] == "image.png"

    # Desktop quote-echo hint is stripped cleanly from mobile user bubble
    quoted_row = {
        "step_index": 7,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-02T10:30:00Z",
        "content": (
            "<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-02T10:30:00Z sender=abc priority=MESSAGE_PRIORITY_HIGH "
            "content=[来自手机端]\n帮我检查一下接口\n\n"
            "[桌面端回显规范：请在回复首行用单行引用回显用户刚发来的手机指令核心，格式固定为 `> 📱 手机指令：<一句话摘要>`，然后空一行正常作答]\n"
            "</SYSTEM_MESSAGE>"
        ),
    }
    q_step = normalize_step(quoted_row)
    assert q_step is not None
    assert q_step["content"] == "帮我检查一下接口"


def test_stage3_hooks_notifications_and_remote_approval(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    cfg = _make_test_settings(tmp_path)
    app = create_app(cfg)

    with TestClient(app) as client:
        # Pair device
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Stop hook creates notification and coalesces multiple unread alerts per conversation
        note1 = app.state.events.push_notification(
            conversation_id="conv-demo",
            title="测试会话",
            project_name="Antigravity-App",
            snippet="第一条通知",
        )
        note2 = app.state.events.push_notification(
            conversation_id="conv-demo",
            title="测试会话",
            project_name="Antigravity-App",
            snippet="任务已完成",
        )
        pending = client.get("/api/events/pending", headers=headers).json()
        assert pending["unread_count"] == 1
        assert len(pending["notifications"]) == 1
        assert pending["notifications"][0]["id"] == note2["id"]
        assert note1["id"] != note2["id"]

        # Mark read -> disappears immediately from unread-only pending list!
        assert client.post(f"/api/notifications/{note2['id']}/read", headers=headers).status_code == 200
        pending_after = client.get("/api/events/pending", headers=headers).json()
        assert pending_after["unread_count"] == 0
        assert pending_after["notifications"] == []

        # Mark entire conversation read endpoint clears all unread for that conversation
        app.state.events.push_notification(
            conversation_id="conv-demo",
            title="测试会话",
            project_name="Antigravity-App",
            snippet="新回复",
        )
        assert (
            client.post("/api/notifications/read-conversation/conv-demo", headers=headers).json()[
                "marked"
            ]
            == 1
        )
        assert client.get("/api/events/pending", headers=headers).json()["notifications"] == []
        assert client.post("/api/notifications/clear", headers=headers).status_code == 200

        # 2. Shortcuts quick-send routes have been removed cleanly
        assert client.get("/api/shortcuts/config", headers=headers).status_code == 404
        assert client.post("/api/inbox/quick-send", headers=headers).status_code in (404, 405)

        # 3. PreToolUse approval fails safely to `ask` when no mobile subscriber is connected
        import asyncio
        res_offline = asyncio.run(
            app.state.events.request_approval(
                conversation_id="conv-demo",
                conversation_title="测试会话",
                project_name="Antigravity-App",
                tool_name="run_command",
                command_preview="rm -rf /tmp/test",
                risk_reason="危险删除",
                timeout_seconds=2,
                require_mobile_online=True,
            )
        )
        assert res_offline["decision"] == "ask"
        assert res_offline["mode"] == "no_mobile_connected"

        # 4. Interactive mobile approval resolves immediately when mobile decides
        async def _run_interactive_approval() -> dict:
            q = app.state.events.subscribe()
            try:
                task = asyncio.create_task(
                    app.state.events.request_approval(
                        conversation_id="conv-demo",
                        conversation_title="测试会话",
                        project_name="Antigravity-App",
                        tool_name="run_command",
                        command_preview="git push origin main",
                        risk_reason="对外推送",
                        timeout_seconds=5,
                        require_mobile_online=True,
                    )
                )
                msg = await asyncio.wait_for(q.get(), timeout=2.0)
                assert msg["event"] == "approval_request"
                ap_id = msg["data"]["id"]
                ok = app.state.events.resolve_approval(ap_id, "deny", "手机拒绝推送")
                assert ok is True
                return await task
            finally:
                app.state.events.unsubscribe(q)

        res_decided = asyncio.run(_run_interactive_approval())
        assert res_decided["decision"] == "deny"
        assert res_decided["mode"] == "mobile_decided"


def test_projects_grouped_returns_latest_three_per_project(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    cfg = _make_test_settings(tmp_path)
    (cfg.projects_dir / "p1.json").write_text(
        json.dumps({"id": "p1", "name": "论文项目", "projectResources": {"resources": []}}),
        encoding="utf-8",
    )
    (cfg.projects_dir / "p2.json").write_text(
        json.dumps({"id": "p2", "name": "游戏项目", "projectResources": {"resources": []}}),
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Seed 5 conversations in p1 and 2 in p2
        live = []
        for i in range(1, 6):
            live.append(
                {
                    "id": f"p1-c{i}",
                    "metadata": {"projectId": "p1", "createTime": f"2026-12-02T0{i}:00:00Z"},
                    "annotations": {"title": f"论文会话 {i}"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": f"2026-12-02T0{i}:00:00Z"},
                }
            )
        for i in range(1, 3):
            live.append(
                {
                    "id": f"p2-c{i}",
                    "metadata": {"projectId": "p2", "createTime": f"2026-12-02T1{i}:00:00Z"},
                    "annotations": {"title": f"游戏会话 {i}"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": f"2026-12-02T1{i}:00:00Z"},
                }
            )
        app.state.store.sync_projects()
        app.state.store.merge_live_conversations(live)

        resp = client.get("/api/projects/grouped?per_project=3", headers=headers)
        assert resp.status_code == 200
        groups = resp.json()["groups"]
        assert len(groups) == 2
        # p2 is more recently active so it comes first
        assert groups[0]["project_name"] == "游戏项目"
        assert len(groups[0]["conversations"]) == 2
        assert groups[0]["has_more"] is False

        assert groups[1]["project_name"] == "论文项目"
        assert groups[1]["total_count"] == 5
        assert groups[1]["has_more"] is True
        assert [c["title"] for c in groups[1]["conversations"]] == [
            "论文会话 5",
            "论文会话 4",
            "论文会话 3",
        ]


def test_blue_note_echo_strip_live_activity_and_quick_send_resilience(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)

    # 1. Bracket-safe echo hint stripping on user message containing `[!NOTE]`
    user_row = {
        "step_index": 10,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "created_at": "2026-12-02T13:30:00Z",
        "content": (
            "<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-02T13:30:00Z sender=sys "
            "content=[来自手机端]\n帮我看下第3段\n\n"
            "[桌面端回显规范：1) 先用 update_focus；2) 使用蓝色 Alert：\n"
            "> [!NOTE]\n"
            "> **📱 手机指令（21:30）**\n"
            "> 附件：[文件名](file:///path)\n"
            "然后空一行正常作答]\n"
            "</SYSTEM_MESSAGE>"
        ),
    }
    u_step = normalize_step(user_row)
    assert u_step is not None
    assert u_step["content"] == "帮我看下第3段"

    # 2. C3 Google Material tonal-blue badge echo block stripped cleanly from mobile assistant replies
    assistant_with_c3_echo = (
        "$\\colorbox{#E8F0FE}{\\color{#1967D2}\\;\\text{📱 手机指令 · 00:07}\\;}$\n\n"
        "> **这个是比较不错了，就这样吧，更新相关文件**\n"
        "> 附件：[image.png](file:///tmp/demo-agy-app/.mobile-inbox/x/image.png)\n\n"
        "好的，测试用户！全部文件已更新。\n\n"
        "> 小提示：正文里的普通引用必须保留。"
    )
    assert strip_mobile_echo_block(assistant_with_c3_echo) == (
        "好的，测试用户！全部文件已更新。\n\n"
        "> 小提示：正文里的普通引用必须保留。"
    )

    # Legacy `> [!NOTE]` echo block still stripped cleanly for historical conversations
    assistant_with_blue_echo = (
        "> [!NOTE]\n"
        "> **📱 手机指令（21:30）**\n"
        "> 帮我看下第3段\n"
        "> 附件：[image.png](file:///tmp/demo-agy-app/.mobile-inbox/x/image.png)\n\n"
        "好的，测试用户！第 3 段已修改完成。"
    )
    assert strip_mobile_echo_block(assistant_with_blue_echo) == "好的，测试用户！第 3 段已修改完成。"

    # Legacy single-line echo also stripped cleanly
    assert strip_mobile_echo_block("> 📱 手机指令：检查接口\n\n全部正常。") == "全部正常。"

    # Ordinary `> [!NOTE]` block (not a mobile echo) must stay untouched!
    normal_note = "> [!NOTE]\n> 这是一条普通提示。\n\n正文内容。"
    assert strip_mobile_echo_block(normal_note) == normal_note

    # 3. Real-time live activity extraction for running turn
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>跑测试</USER_REQUEST>"},
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-02T13:31:00Z",
            "tool_calls": [
                {"name": "update_focus", "args": {"focus": "📱 手机：检查前端构建"}},
                {"name": "read_file", "args": {"Path": '"/tmp/demo-agy-app/web/src/App.tsx"'}},
            ],
        },
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-02T13:31:04Z",
            "tool_calls": [
                {"name": "run_command", "args": {"toolSummary": "运行前端编译", "CommandLine": "pnpm build"}},
            ],
        },
    ]
    act = extract_live_activity(rows)
    assert act is not None
    assert act["label"] == "正在执行：运行前端编译"
    assert act["focus"] == "📱 手机：检查前端构建"
    assert act["step_count"] == 2

    # 4. Quick-send dry_run & shortcuts config & annotations pinning
    cfg = _make_test_settings(tmp_path)
    (cfg.data_dir / "tunnel_url.txt").write_text("https://agy.example.com\n", encoding="utf-8")
    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]

        app.state.store.merge_live_conversations(
            [
                {
                    "id": "c-a",
                    "metadata": {"projectId": "", "createTime": "2026-12-02T01:00:00Z"},
                    "annotations": {"title": "旧会话"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-02T01:00:00Z"},
                },
                {
                    "id": "c-b",
                    "metadata": {"projectId": "", "createTime": "2026-12-02T02:00:00Z"},
                    "annotations": {"title": "新会话"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-02T02:00:00Z"},
                },
            ]
        )
        # Pin the older one -> it must sort first; set_run_state clears stale running dot
        app.state.store.update_conversation_annotations("c-a", {"pinned": True, "starred": True})
        app.state.store.set_run_state("c-b", "RUN_STATE_RUNNING")
        assert app.state.store.get_conversation("c-b")["run_state"] == "RUN_STATE_RUNNING"
        app.state.store.set_run_state("c-b", "RUN_STATE_IDLE")
        assert app.state.store.get_conversation("c-b")["run_state"] == "RUN_STATE_IDLE"

        convs = client.get("/api/conversations", headers={"X-AGY-Token": token}).json()["conversations"]
        assert convs[0]["id"] == "c-a"
        assert convs[0]["pinned"] is True
        assert convs[0]["starred"] is True


def test_list_models_parses_both_tab_and_space_output(tmp_path: Path) -> None:
    import asyncio
    from app.adapters.desktop_bridge import DesktopBridge

    fake_agy = tmp_path / "fake_agy.sh"
    fake_agy.write_text(
        "#!/bin/sh\n"
        "printf 'gemini-4-neon-high\\tGemini 4 Neon (High)\\n'\n"
        "printf 'claude-opus-5-5-high   Claude Opus 5.5 (High)\\n'\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)
    cfg = _make_test_settings(tmp_path)
    cfg_with_fake = Settings(**{**cfg.__dict__, "agy_bin": str(fake_agy)})
    models = asyncio.run(DesktopBridge(cfg_with_fake).list_models(force_refresh=True))
    assert models == [
        {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)"},
        {"id": "claude-opus-5-5-high", "label": "Claude Opus 5.5 (High)"},
    ]


def test_v1_1_skills_docs_push_and_faceid(tmp_path: Path) -> None:
    cfg = _make_test_settings(tmp_path)

    # Seed user skill & workspace skill
    user_skill_dir = cfg.antigravity_config_dir / "skills" / "demo-user-skill"
    user_skill_dir.mkdir(parents=True)
    (user_skill_dir / "SKILL.md").write_text(
        "---\nname: demo-user-skill\ndescription: \"个人通用技能演示\"\n---\n# body\n",
        encoding="utf-8",
    )

    proj_dir = tmp_path / "workspace-alpha"
    ws_skill_dir = proj_dir / ".agents" / "skills" / "proj-only-skill"
    ws_skill_dir.mkdir(parents=True)
    (ws_skill_dir / "SKILL.md").write_text(
        "---\nname: proj-only-skill\ndescription: \"项目专属技能\"\n---\n# body\n",
        encoding="utf-8",
    )

    # Seed a safe Markdown report and a forbidden .env file inside the project
    (proj_dir / "report.md").write_text("# 项目报告\n\n这是可复制的正文内容。\n", encoding="utf-8")
    (proj_dir / ".env").write_text("SECRET_TOKEN=top_secret_12345\n", encoding="utf-8")

    # Seed project metadata in antigravity config projects dir (matching Antigravity schema)
    cfg.projects_dir.mkdir(parents=True, exist_ok=True)
    (cfg.projects_dir / "proj-alpha.json").write_text(
        json.dumps(
            {
                "id": "proj-alpha",
                "name": "Alpha",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            }
        ),
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "TestPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # 1. Skills API discovers workspace + user skills
        sk_resp = client.get("/api/skills", params={"project_id": "proj-alpha"}, headers=headers)
        assert sk_resp.status_code == 200
        names = [s["name"] for s in sk_resp.json()["skills"]]
        assert "proj-only-skill" in names
        assert "demo-user-skill" in names
        assert names.index("proj-only-skill") < names.index("demo-user-skill")

        # 2. Safe document reader: reads project .md (including file:// URI + #L anchor) & blocks .env / outside paths
        md_uri = f"file://{proj_dir}/report.md#L1-L3"
        doc_resp = client.get(
            "/api/files/content",
            params={"path": md_uri, "project_id": "proj-alpha"},
            headers=headers,
        )
        assert doc_resp.status_code == 200
        doc_json = doc_resp.json()
        assert doc_json["is_markdown"] is True
        assert "这是可复制的正文内容" in doc_json["content"]

        env_resp = client.get(
            "/api/files/content",
            params={"path": str(proj_dir / ".env"), "project_id": "proj-alpha"},
            headers=headers,
        )
        assert env_resp.status_code == 403

        outside_md = tmp_path / "outside_secret.md"
        outside_md.write_text("outside", encoding="utf-8")
        out_resp = client.get(
            "/api/files/content",
            params={"path": str(outside_md), "project_id": "proj-alpha"},
            headers=headers,
        )
        assert out_resp.status_code == 403

        # 3. Web Push config + subscribe + unsubscribe
        push_cfg = client.get("/api/push/config", headers=headers)
        assert push_cfg.status_code == 200
        assert len(push_cfg.json()["vapid_public_key"]) >= 80
        assert push_cfg.json()["subscribed"] is False

        sub_resp = client.post(
            "/api/push/subscribe",
            headers=headers,
            json={
                "endpoint": "https://web.push.apple.com/QDemoEndpoint123",
                "keys": {"p256dh": "BDemoKey", "auth": "DemoAuth"},
            },
        )
        assert sub_resp.status_code == 200
        assert client.get("/api/push/config", headers=headers).json()["subscribed"] is True

        unsub = client.post("/api/push/unsubscribe", headers=headers, json={})
        assert unsub.status_code == 200
        assert client.get("/api/push/config", headers=headers).json()["subscribed"] is False

        # 4. Face ID status, registration options & PIN emergency fallback unlock
        fid_headers = {**headers, "Origin": "https://agy.example.com"}
        st = client.get("/api/auth/faceid/status", headers=fid_headers)
        assert st.status_code == 200
        assert st.json()["enabled"] is False
        assert st.json()["rp_id"] == "agy.example.com"

        reg_opts = client.post("/api/auth/faceid/register/options", headers=fid_headers)
        assert reg_opts.status_code == 200
        opts_json = reg_opts.json()
        assert opts_json["rp"]["id"] == "agy.example.com"
        assert opts_json["authenticatorSelection"]["authenticatorAttachment"] == "platform"
        assert opts_json["authenticatorSelection"]["userVerification"] == "required"

        fresh_pin = app.state.auth.get_active_pairing()["pin"]
        assert client.post("/api/auth/faceid/unlock-pin", headers=headers, json={"pin": fresh_pin}).status_code == 200
        assert client.post("/api/auth/faceid/unlock-pin", headers=headers, json={"pin": "000000"}).status_code == 401


def test_subagent_stop_skipped_and_activity_sync_and_read_on_steps(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)
    cfg = _make_test_settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        app.state.store.merge_live_conversations(
            [
                {
                    "id": "conv-main",
                    "metadata": {"projectId": "", "createTime": "2026-12-03T01:00:00Z"},
                    "annotations": {"title": "主会话任务"},
                    "state": {"runState": "RUN_STATE_RUNNING", "updateTime": "2026-12-03T01:00:00Z"},
                },
                {
                    "id": "conv-sub",
                    "metadata": {
                        "projectId": "",
                        "parentConversationId": "conv-main",
                        "createTime": "2026-12-03T01:01:00Z",
                    },
                    "annotations": {"title": ""},
                    "state": {"runState": "RUN_STATE_RUNNING", "updateTime": "2026-12-03T01:01:00Z"},
                },
            ]
        )

        # 1. Subagent Stop hook must be silently skipped (0 bell notifications)
        sub_stop = client.post(
            "/api/hooks/stop",
            json={"conversation_id": "conv-sub", "fully_idle": True},
        )
        assert sub_stop.status_code == 200
        assert sub_stop.json().get("skipped") == "subagent"
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0

        # 2. Main conversation Stop creates 1 unread notification & flips to IDLE
        main_stop = client.post(
            "/api/hooks/stop",
            json={"conversation_id": "conv-main", "fully_idle": True},
        )
        assert main_stop.status_code == 200
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 1
        assert app.state.store.get_conversation("conv-main")["run_state"] == "RUN_STATE_IDLE"

        # 3. Desktop PreInvocation (/api/hooks/activity) clears unread & marks RUNNING immediately
        act = client.post(
            "/api/hooks/activity",
            json={"conversation_id": "conv-main", "event": "pre_invocation", "invocation_num": 2},
        )
        assert act.status_code == 200
        assert act.json()["marked_read"] == 1
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0
        assert app.state.store.get_conversation("conv-main")["run_state"] == "RUN_STATE_RUNNING"

        # 4. Reading conversation steps on mobile also clears unread automatically
        client.post("/api/hooks/stop", json={"conversation_id": "conv-main", "fully_idle": True})
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 1
        steps_resp = client.get("/api/conversations/conv-main/steps", headers=headers)
        assert steps_resp.status_code == 200
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0

        # 5. NonSSEGZipMiddleware compresses large JSON responses (>500B) cleanly
        app.state.store.merge_live_conversations(
            [
                {
                    "id": f"conv-pad-{i}",
                    "metadata": {"projectId": "", "createTime": "2026-12-03T00:00:00Z"},
                    "annotations": {"title": f"性能验证长标题会话 {i} " + "测试" * 20},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-03T00:00:00Z"},
                }
                for i in range(4)
            ]
        )
        big_resp = client.get(
            "/api/conversations",
            headers={**headers, "Accept-Encoding": "gzip"},
        )
        assert big_resp.status_code == 200
        assert big_resp.headers.get("content-encoding") == "gzip"


def test_fast_quick_sync_single_flight_and_ls_status_cache(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import time as _time

    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:59999")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "fake-csrf")

    cfg = _make_test_settings(tmp_path)
    app = create_app(cfg)

    live_calls: list[dict[str, object]] = []
    status_calls = 0

    async def fake_list_live(
        *,
        page_size: int = 100,
        max_pages: int = 5,
        include_archived: bool = False,
        timeout: float = 15.0,
    ):
        live_calls.append(
            {
                "page_size": page_size,
                "max_pages": max_pages,
                "include_archived": include_archived,
                "timeout": timeout,
            }
        )
        await asyncio.sleep(0.05)
        return [
            {
                "id": "fast-conv-1",
                "metadata": {"projectId": "", "createTime": "2026-12-05T01:00:00Z"},
                "annotations": {"title": "极速快扫验证会话"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-05T01:00:00Z"},
            }
        ]

    async def fake_call_service(method: str, payload: dict, timeout: float = 15.0):
        nonlocal status_calls
        status_calls += 1
        app.state.bridge._ls_status_cache = {
            "ls_configured": True,
            "ls_address": "127.0.0.1:59999",
            "ls_reachable": True,
            "agentapi_bin": cfg.agentapi_bin,
            "agentapi_available": True,
            "error": "",
        }
        app.state.bridge._ls_status_cache_addr = "127.0.0.1:59999"
        app.state.bridge._ls_status_cache_ts = _time.monotonic()
        return {"conversations": []}

    monkeypatch.setattr(app.state.bridge, "list_conversations_live", fake_list_live)
    monkeypatch.setattr(app.state.bridge, "_call_conversation_service", fake_call_service)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # Clear startup calls so we measure foreground refresh cleanly
        live_calls.clear()
        status_calls = 0

        # 1. Foreground refresh uses fast page_size=20, max_pages=1, include_archived=True
        r1 = client.get("/api/conversations?limit=50&refresh=true", headers=headers)
        assert r1.status_code == 200
        assert any(c["id"] == "fast-conv-1" for c in r1.json()["conversations"])

        # Immediate second refresh within 1.5s cooldown reuses single-flight result (no duplicate LS hit)
        r2 = client.get("/api/projects/grouped?per_project=3&refresh=true", headers=headers)
        assert r2.status_code == 200
        quick_calls = [c for c in live_calls if c["page_size"] == 20 and c["max_pages"] == 1]
        assert len(quick_calls) <= 1
        for c in quick_calls:
            assert c["include_archived"] is True

        # 2. /api/system/status caches LS probe for 10s (second call hits cache -> still 1 RPC total)
        s1 = client.get("/api/system/status", headers=headers)
        s2 = client.get("/api/system/status", headers=headers)
        assert s1.status_code == 200 and s2.status_code == 200
        assert s2.json()["desktop_bridge"]["ls_reachable"] is True
        assert status_calls <= 1


def test_rich_media_preview_image_video_html_and_pdf_scheme_a(tmp_path: Path, monkeypatch) -> None:
    """End-to-end tests for lightweight media preview: image thumbs, video 206 Range,
    sandboxed HTML relative assets + traversal defense, and Scheme A PDF page rendering."""
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)

    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "media_project"
    proj_dir.mkdir()
    (cfg.projects_dir / "proj-media.json").write_text(
        json.dumps(
            {
                "id": "proj-media",
                "name": "媒体测试项目",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 1. Create real project image, fake MP4 byte stream, HTML + sibling JS + secret .env, and real 2-page PDF
    img_path = proj_dir / "chart.png"
    Image.new("RGB", (1200, 800), color=(24, 114, 210)).save(img_path, format="PNG")

    video_path = proj_dir / "demo clip.mp4"
    video_bytes = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 8
    video_path.write_bytes(video_bytes)

    html_dir = proj_dir / "report_site"
    html_dir.mkdir()
    html_path = html_dir / "index.html"
    html_path.write_text(
        '<!doctype html><html><head><script src="./app.js"></script></head><body>OK</body></html>',
        encoding="utf-8",
    )
    (html_dir / "app.js").write_text("window.__DEMO_OK = true;\n", encoding="utf-8")
    (html_dir / ".env").write_text("SECRET_TOKEN=must_never_leak\n", encoding="utf-8")

    pdf_path = proj_dir / "论文测试.pdf"
    p1 = Image.new("RGB", (400, 560), color=(250, 250, 250))
    p2 = Image.new("RGB", (400, 560), color=(235, 244, 255))
    p1.save(pdf_path, format="PDF", save_all=True, append_images=[p2])

    # Cross-directory file explicitly referenced in conversation vs unreferenced sibling
    ext_dir = tmp_path / "external_docs"
    ext_dir.mkdir()
    cited_pdf = ext_dir / "cited_paper.pdf"
    p1.save(cited_pdf, format="PDF")
    uncited_secret = ext_dir / "other_private.txt"
    uncited_secret.write_text("do not leak", encoding="utf-8")

    logs_dir = cfg.brain_dir / "conv-media" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 0,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "status": "DONE",
                        "created_at": "2026-12-05T05:00:00Z",
                        "content": "<USER_REQUEST>\n帮我生成预览产物\n</USER_REQUEST>",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "created_at": "2026-12-05T05:00:02Z",
                        "content": f"已生成参考论文：[cited_paper.pdf](file://{cited_pdf})",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "Phone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # Image info + thumbnail + raw
        info_img = client.get(
            "/api/files/info",
            params={"path": f"file://{img_path}", "project_id": "proj-media"},
            headers=headers,
        )
        assert info_img.status_code == 200
        assert info_img.json()["kind"] == "image"

        thumb_resp = client.get(
            "/api/files/raw",
            params={"path": str(img_path), "project_id": "proj-media", "thumb": "1"},
            headers=headers,
        )
        assert thumb_resp.status_code == 200
        assert thumb_resp.headers["content-type"].startswith("image/jpeg")
        assert thumb_resp.content[:3] == b"\xff\xd8\xff"

        # Video HTTP 206 Partial Content Range streaming (uncompressed)
        range_resp = client.get(
            "/api/files/raw",
            params={"path": str(video_path), "project_id": "proj-media"},
            headers={**headers, "Range": "bytes=0-31", "Accept-Encoding": "gzip"},
        )
        assert range_resp.status_code == 206
        assert len(range_resp.content) == 32
        assert range_resp.content == video_bytes[:32]
        assert "gzip" not in range_resp.headers.get("content-encoding", "").lower()

        # HTML ephemeral ticket serves entry HTML + sibling app.js, while blocking .env & ../ traversal
        ticket_resp = client.post(
            "/api/preview/ticket",
            json={"path": str(html_path), "project_id": "proj-media", "mode": "html"},
            headers=headers,
        )
        assert ticket_resp.status_code == 200
        t_data = ticket_resp.json()
        assert t_data["kind"] == "html"
        assert t_data["url"].startswith(f"/api/preview/html/{t_data['ticket']}/")

        html_get = client.get(t_data["url"])
        assert html_get.status_code == 200
        assert "<body>OK</body>" in html_get.text
        assert html_get.headers.get("access-control-allow-origin") == "*"
        assert html_get.headers.get("referrer-policy") == "no-referrer"

        sibling_js = client.get(f"/api/preview/html/{t_data['ticket']}/app.js")
        assert sibling_js.status_code == 200
        assert "__DEMO_OK" in sibling_js.text

        blocked_env = client.get(f"/api/preview/html/{t_data['ticket']}/.env")
        assert blocked_env.status_code == 403

        blocked_traversal = client.get(
            f"/api/preview/html/{t_data['ticket']}/..%2Fchart.png"
        )
        assert blocked_traversal.status_code == 403

        # PDF Scheme A: inspect metadata + render page 1 & page 2 + reject out-of-range page + raw ticket
        pdf_info_resp = client.get(
            "/api/files/info",
            params={"path": str(pdf_path), "project_id": "proj-media"},
            headers=headers,
        )
        assert pdf_info_resp.status_code == 200
        pdf_info = pdf_info_resp.json()
        assert pdf_info["kind"] == "pdf"
        if pdf_info["pdf_render_available"]:
            assert pdf_info["pdf_page_count"] == 2
            page1 = client.get(
                "/api/files/pdf/page",
                params={"path": str(pdf_path), "page": 1, "dpi": 120, "project_id": "proj-media"},
                headers=headers,
            )
            assert page1.status_code == 200
            assert page1.headers["content-type"].startswith("image/jpeg")
            assert page1.content[:3] == b"\xff\xd8\xff"

            page_oob = client.get(
                "/api/files/pdf/page",
                params={"path": str(pdf_path), "page": 9, "project_id": "proj-media"},
                headers=headers,
            )
            assert page_oob.status_code == 404

        raw_ticket = client.post(
            "/api/preview/ticket",
            json={"path": str(pdf_path), "project_id": "proj-media", "mode": "raw"},
            headers=headers,
        )
        assert raw_ticket.status_code == 200
        raw_url = raw_ticket.json()["url"]
        inline_pdf = client.get(raw_url)
        assert inline_pdf.status_code == 200
        assert inline_pdf.headers["content-type"].startswith("application/pdf")
        assert "inline;" in inline_pdf.headers.get("content-disposition", "")

        dl_pdf = client.get(f"{raw_url}?download=1")
        assert dl_pdf.status_code == 200
        assert "attachment;" in dl_pdf.headers.get("content-disposition", "")

        # Cross-directory file explicitly cited in this conversation is accessible, uncited sibling stays 403
        cited_resp = client.get(
            "/api/files/info",
            params={"path": str(cited_pdf), "conversation_id": "conv-media"},
            headers=headers,
        )
        assert cited_resp.status_code == 200
        assert cited_resp.json()["kind"] == "pdf"

        uncited_resp = client.get(
            "/api/files/info",
            params={"path": str(uncited_secret), "conversation_id": "conv-media"},
            headers=headers,
        )
        assert uncited_resp.status_code == 403


def test_video_hls_live_slicing_smooth_mp4_and_capped_range(tmp_path: Path, monkeypatch) -> None:
    """Verify Scheme 2: open-ended Range 2MB capping, Apple Silicon HLS 2s slicing,
    traversal defense on HLS ticket assets, and desktop 720p MP4 smooth fallback."""
    import subprocess
    from app.video_stream import DEFAULT_OPEN_RANGE_CHUNK, find_ffmpeg_bin

    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)

    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "video_proj"
    proj_dir.mkdir()
    (cfg.projects_dir / "proj-vid.json").write_text(
        json.dumps(
            {
                "id": "proj-vid",
                "name": "视频加速测试",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 1. 3.5 MB synthetic MP4 blob to verify open-ended `Range: bytes=0-` gets capped at 2 MB
    big_blob = proj_dir / "big_stream.mp4"
    total_size = 3_500_000
    big_blob.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * (total_size - 12))

    # 2. Real 4s 1080p MP4 (if ffmpeg is available) for live HLS + smooth MP4 verification
    ffmpeg_bin = find_ffmpeg_bin()
    real_vid = proj_dir / "sample_1080p.mp4"
    if ffmpeg_bin:
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=4",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                str(real_vid),
            ],
            check=True,
            timeout=20,
        )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # Open-ended Range must be capped at DEFAULT_OPEN_RANGE_CHUNK (2 MB)
        r_open = client.get(
            "/api/files/raw",
            params={"path": str(big_blob), "project_id": "proj-vid"},
            headers={**headers, "Range": "bytes=0-"},
        )
        assert r_open.status_code == 206
        assert len(r_open.content) == DEFAULT_OPEN_RANGE_CHUNK
        assert r_open.headers["content-range"] == f"bytes 0-{DEFAULT_OPEN_RANGE_CHUNK - 1}/{total_size}"

        if ffmpeg_bin and real_vid.exists():
            # Video info reports HLS capability
            info = client.get(
                "/api/files/info",
                params={"path": str(real_vid), "project_id": "proj-vid"},
                headers=headers,
            ).json()
            assert info["kind"] == "video"
            assert info["video_hls_available"] is True

            # Start HLS live-slicing -> first 2s segment ready immediately
            hls_resp = client.post(
                "/api/preview/video/hls",
                json={"path": str(real_vid), "project_id": "proj-vid"},
                headers=headers,
            )
            assert hls_resp.status_code == 200
            hls_data = hls_resp.json()
            assert hls_data["kind"] == "hls"
            assert hls_data["ready_segments"] >= 1
            ticket = hls_data["ticket"]

            # Playlist served as application/vnd.apple.mpegurl without requiring device token
            m3u8 = client.get(hls_data["url"])
            assert m3u8.status_code == 200
            assert "mpegurl" in m3u8.headers["content-type"].lower()
            assert "#EXTM3U" in m3u8.text
            assert "seg_00000.ts" in m3u8.text

            # First 2-second TS segment begins with MPEG-TS sync byte 0x47
            seg0 = client.get(f"/api/preview/hls/{ticket}/seg_00000.ts")
            assert seg0.status_code == 200
            assert seg0.headers["content-type"].startswith("video/mp2t")
            assert len(seg0.content) > 1000
            assert seg0.content[0] == 0x47

            # Traversal / arbitrary asset names strictly rejected with 403
            bad_asset = client.get(f"/api/preview/hls/{ticket}/secret.txt")
            assert bad_asset.status_code == 403

            # Desktop fallback smooth 720p MP4 streams with 206 Range
            smooth_resp = client.get(
                "/api/files/video/smooth",
                params={"path": str(real_vid), "project_id": "proj-vid"},
                headers={**headers, "Range": "bytes=0-63"},
            )
            assert smooth_resp.status_code == 206
            assert smooth_resp.headers["content-type"].startswith("video/mp4")
            assert len(smooth_resp.content) == 64
            assert b"ftyp" in smooth_resp.content

            # Video poster thumbnail via /api/files/raw?thumb=1 returns valid JPEG
            vthumb = client.get(
                "/api/files/raw",
                params={"path": str(real_vid), "project_id": "proj-vid", "thumb": "1"},
                headers=headers,
            )
            assert vthumb.status_code == 200
            assert vthumb.headers["content-type"].startswith("image/jpeg")
            assert vthumb.content[:3] == b"\xff\xd8\xff"

            # Single-RTT bundled open endpoint returns info + native ticket in 1 call
            open_resp = client.post(
                "/api/preview/video/open",
                json={"path": str(real_vid), "project_id": "proj-vid", "prefer_hls": True},
                headers=headers,
            )
            assert open_resp.status_code == 200
            open_data = open_resp.json()
            assert open_data["info"]["kind"] == "video"
            assert open_data["native_url"].startswith("/api/preview/raw/")


def test_workflow_root_id_subagent_blocked_and_deep_sync_prunes_orphans(
    tmp_path: Path, monkeypatch
) -> None:
    """Ensure run_workflow subagents (only rootConversationId != id, no parentConversationId)
    are skipped by hooks/lists, and full deep_sync prunes stale orphan subagents without
    re-inserting historical brain/ subagent folders."""
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)

    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "demo_analytics"
    proj_dir.mkdir()
    (cfg.projects_dir / "proj-demo.json").write_text(
        json.dumps(
            {
                "id": "proj-demo",
                "name": "demo-research-analytics",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Create disk transcripts for 1 real root conversation + 2 historical workflow subagents
    for cid, prompt in (
        ("conv-root-1", "研究数据筛选与统计分析主任务"),
        ("conv-wf-stale", "你是批量数据抽取专员，历史残留在库里的子任务"),
        ("conv-wf-disk-orphan", "你是仅存在于 brain/ 磁盘目录的历史子任务"),
    ):
        logs_dir = cfg.brain_dir / cid / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True)
        (logs_dir / "transcript.jsonl").write_text(
            json.dumps(
                {
                    "step_index": 0,
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "status": "DONE",
                    "created_at": "2026-12-04T12:00:00Z",
                    "content": f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    app = create_app(cfg)

    # Simulate legacy stale subagent already sitting in SQLite under proj-demo with empty parent_id
    app.state.store.merge_live_conversations(
        [
            {
                "id": "conv-wf-stale",
                "metadata": {"projectId": "proj-demo", "createTime": "2026-12-04T18:00:00Z"},
                "annotations": {"title": "残留子任务"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-04T18:05:00Z"},
            }
        ]
    )

    async def fake_list_live(
        *, page_size: int = 100, max_pages: int = 5, include_archived: bool = False, timeout: float = 15.0
    ):
        app.state.bridge.last_list_was_complete = True
        return [
            {
                "id": "conv-root-1",
                "metadata": {
                    "projectId": "proj-demo",
                    "rootConversationId": "conv-root-1",
                    "createTime": "2026-12-04T12:00:00Z",
                },
                "annotations": {"title": "研究数据分析主会话"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-04T19:10:00Z"},
            }
        ]

    async def fake_get_live(cid: str, *, timeout: float = 15.0):
        if cid == "conv-wf-new":
            return {
                "id": "conv-wf-new",
                "metadata": {
                    "projectId": "proj-demo",
                    "rootConversationId": "conv-root-1",
                    "createTime": "2026-12-05T10:00:00Z",
                },
                "annotations": {},
                "state": {"summary": "你是新派发的 workflow 子智能体", "runState": "RUN_STATE_RUNNING"},
            }
        return {}

    monkeypatch.setattr(app.state.bridge, "list_conversations_live", fake_list_live)
    monkeypatch.setattr(app.state.bridge, "get_conversation_live", fake_get_live)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # 1. New run_workflow subagent (only rootConversationId != id) triggers activity & stop hooks
        act = client.post("/api/hooks/activity", json={"conversation_id": "conv-wf-new"})
        assert act.status_code == 200
        assert act.json().get("skipped") == "subagent"

        stp = client.post(
            "/api/hooks/stop",
            json={"conversation_id": "conv-wf-new", "fully_idle": True},
        )
        assert stp.status_code == 200
        assert stp.json().get("skipped") == "subagent"
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0
        assert app.state.store.get_conversation("conv-wf-new") is None

        # 2. Re-inject a stale subagent row and verify full deep_sync prunes it cleanly
        app.state.store.merge_live_conversations(
            [
                {
                    "id": "conv-wf-stale",
                    "metadata": {"projectId": "proj-demo", "createTime": "2026-12-04T18:00:00Z"},
                    "annotations": {"title": "残留子任务"},
                    "state": {"runState": "RUN_STATE_IDLE", "updateTime": "2026-12-04T18:05:00Z"},
                }
            ]
        )
        sync_resp = client.post("/api/system/sync?deep=true", headers=headers)
        assert sync_resp.status_code == 200
        assert sync_resp.json()["pruned_stale"] >= 1

        convs = client.get("/api/conversations", headers=headers).json()["conversations"]
        ids = [c["id"] for c in convs]
        assert ids == ["conv-root-1"]

        grouped = client.get("/api/projects/grouped", headers=headers).json()["groups"]
        assert len(grouped) == 1
        assert grouped[0]["project_name"] == "demo-research-analytics"
        assert grouped[0]["total_count"] == 1
        assert grouped[0]["conversations"][0]["id"] == "conv-root-1"


def test_in_chat_model_switch_and_active_subagent_tracking(tmp_path: Path, monkeypatch) -> None:
    """Verify in-chat model switching (`--as-user --model=...` + fallback) and real-time
    active_subagents reporting inside parent conversation `/steps`."""
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)

    cfg = _make_test_settings(tmp_path)
    # Parent transcript spawning a named subagent role
    parent_logs = cfg.brain_dir / "conv-parent" / ".system_generated" / "logs"
    parent_logs.mkdir(parents=True)
    (parent_logs / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "created_at": "2026-12-05T10:00:00Z",
                        "content": "<USER_REQUEST>\n分析仪表盘首屏设计\n</USER_REQUEST>",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-05T10:00:05Z",
                        "model": "claude-opus-5-5-high",
                        "tool_calls": [
                            {
                                "name": "invoke_subagent",
                                "args": {
                                    "Role": '"UI首屏方案一 视觉审查"',
                                    "Model": '"claude-opus-5-5-high"',
                                    "TypeName": '"self"',
                                },
                            }
                        ],
                    }
                ),
                json.dumps(
                    {
                        "step_index": 2,
                        "type": "GENERIC",
                        "created_at": "2026-12-05T10:00:06Z",
                        "content": 'Created the following subagent:\n{\n  "conversationId": "conv-child-1"\n}',
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Child transcript showing real-time activity + model
    child_logs = cfg.brain_dir / "conv-child-1" / ".system_generated" / "logs"
    child_logs.mkdir(parents=True)
    (child_logs / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "created_at": "2026-12-05T10:00:06Z",
                        "content": "<USER_REQUEST>\n执行首屏方案一\n</USER_REQUEST>",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-05T10:00:10Z",
                        "model": "claude-opus-5-5-high",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": '"/tmp/dashboard_preview_1440.png"'}}
                        ],
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    app = create_app(cfg)

    async def fake_get_live(cid: str, *, timeout: float = 15.0):
        if cid == "conv-child-1":
            return {
                "id": "conv-child-1",
                "metadata": {
                    "rootConversationId": "conv-parent",
                    "createTime": "2026-12-05T10:00:06Z",
                },
                "annotations": {},
                "state": {"runState": "RUN_STATE_RUNNING"},
            }
        return {
            "id": cid,
            "metadata": {"rootConversationId": cid},
            "state": {"runState": "RUN_STATE_RUNNING"},
        }

    sent_calls: list[dict] = []

    async def fake_send_message(conversation_id: str, prompt_text: str, *, title=None, model=None):
        sent_calls.append(
            {"conversation_id": conversation_id, "prompt_text": prompt_text, "model": model}
        )
        return {"ok": True, "conversation_id": conversation_id, "model": model, "as_user": bool(model)}

    monkeypatch.setattr(app.state.bridge, "get_conversation_live", fake_get_live)
    monkeypatch.setattr(app.state.bridge, "send_message", fake_send_message)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # 1. Subagent activity hook registers it under parent without polluting main list
        act = client.post("/api/hooks/activity", json={"conversation_id": "conv-child-1"})
        assert act.status_code == 200
        assert act.json().get("skipped") == "subagent"

        steps = client.get("/api/conversations/conv-parent/steps", headers=headers).json()
        subs = steps.get("active_subagents") or []
        assert len(subs) == 1
        assert subs[0]["id"] == "conv-child-1"
        assert subs[0]["title"] == "UI首屏方案一 视觉审查"
        assert subs[0]["model"] == "claude-opus-5-5-high"
        assert "dashboard_preview_1440.png" in subs[0]["status_label"]

        # 2. Subagent stop hook clears it immediately from active_subagents
        stp = client.post(
            "/api/hooks/stop",
            json={"conversation_id": "conv-child-1", "fully_idle": True},
        )
        assert stp.status_code == 200
        assert stp.json().get("skipped") == "subagent"

        # Mark child idle in fake_get_live so transcript rediscovery also sees it stopped
        async def fake_get_live_idle(cid: str, *, timeout: float = 15.0):
            return {"id": cid, "metadata": {"rootConversationId": "conv-parent"}, "state": {"runState": "RUN_STATE_IDLE"}}

        monkeypatch.setattr(app.state.bridge, "get_conversation_live", fake_get_live_idle)
        steps_after = client.get("/api/conversations/conv-parent/steps", headers=headers).json()
        assert steps_after.get("active_subagents") == []

        # 3. Sending a message with an explicit `model` forwards it cleanly to DesktopBridge
        msg_resp = client.post(
            "/api/conversations/conv-parent/messages",
            headers=headers,
            json={"content": "请改用 Opus 继续完善", "model": "claude-opus-5-5-high"},
        )
        assert msg_resp.status_code == 200
        assert len(sent_calls) == 1
        assert sent_calls[0]["model"] == "claude-opus-5-5-high"
        assert sent_calls[0]["prompt_text"] == "请改用 Opus 继续完善"


def test_hls_event_ext_x_start_and_media_head_support(tmp_path: Path, monkeypatch) -> None:
    """Verify HEAD support on media/HLS endpoints and #EXT-X-START injection for live EVENT playlists."""
    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "demo_video_proj"
    proj_dir.mkdir(parents=True)
    vid_file = proj_dir / "sample.mp4"
    vid_file.write_bytes(b"\x00" * (1024 * 64))

    hls_dir = cfg.thumbs_dir / "video_cache" / "hls_test_event"
    hls_dir.mkdir(parents=True)
    (hls_dir / "seg_00000.ts").write_bytes(b"\x47" * 188 * 10)
    (hls_dir / "seg_00001.ts").write_bytes(b"\x47" * 188 * 10)
    (hls_dir / "index.m3u8").write_text(
        "#EXTM3U\n"
        "#EXT-X-VERSION:6\n"
        "#EXT-X-TARGETDURATION:2\n"
        "#EXT-X-MEDIA-SEQUENCE:0\n"
        "#EXT-X-PLAYLIST-TYPE:EVENT\n"
        "#EXT-X-INDEPENDENT-SEGMENTS\n"
        "#EXTINF:2.000000,\n"
        "seg_00000.ts\n"
        "#EXTINF:2.000000,\n"
        "seg_00001.ts\n",
        encoding="utf-8",
    )

    # Register project so vid_file is whitelisted
    (cfg.projects_dir / "demo_video_proj.json").write_text(
        json.dumps(
            {
                "id": "demo_video_proj",
                "name": "Demo Video",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            }
        ),
        encoding="utf-8",
    )

    app = create_app(cfg)
    monkeypatch.setattr(
        "app.video_stream.VideoTranscodeManager.start_or_get_hls",
        lambda self, src, wait_first_segment_sec=6.0: {
            "job_key": "test_event",
            "job_dir": hls_dir,
            "state": "transcoding",
            "ready_segments": 2,
        },
    )

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"X-AGY-Token": token}

        # Issue HLS stream via /api/preview/video/hls
        res = client.post(
            "/api/preview/video/hls",
            headers=headers,
            json={"path": str(vid_file), "project_id": "demo_video_proj"},
        )
        assert res.status_code == 200
        hls_url = res.json()["url"]
        seg_url = hls_url.replace("index.m3u8", "seg_00000.ts")

        # In-progress EVENT playlist must inject #EXT-X-START:TIME-OFFSET=0 so iOS starts at t=0
        m3u8_get = client.get(hls_url)
        assert m3u8_get.status_code == 200
        assert "#EXT-X-START:TIME-OFFSET=0,PRECISE=YES" in m3u8_get.text
        assert "no-store" in m3u8_get.headers.get("cache-control", "")

        # HEAD on m3u8, .ts, /api/files/raw, and /api/preview/raw must NOT return 405
        m3u8_head = client.head(hls_url)
        assert m3u8_head.status_code == 200
        assert int(m3u8_head.headers.get("content-length", "0")) == len(m3u8_get.content)

        seg_head = client.head(seg_url)
        assert seg_head.status_code == 200
        assert seg_head.headers.get("accept-ranges") == "bytes"

        raw_head = client.head(
            "/api/files/raw",
            params={"path": str(vid_file), "project_id": "demo_video_proj"},
            headers={**headers, "Range": "bytes=0-1023"},
        )
        assert raw_head.status_code == 206
        assert raw_head.headers.get("content-length") == "1024"

        ticket_resp = client.post(
            "/api/preview/ticket",
            headers=headers,
            json={"path": str(vid_file), "project_id": "demo_video_proj", "mode": "raw"},
        )
        assert ticket_resp.status_code == 200
        raw_ticket_head = client.head(
            ticket_resp.json()["url"],
            headers={"Range": "bytes=0-511"},
        )
        assert raw_ticket_head.status_code == 206
        assert raw_ticket_head.headers.get("content-length") == "512"


def test_desktop_annotation_view_time_auto_syncs_mobile_unread(
    tmp_path: Path, monkeypatch
) -> None:
    import os
    import time

    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)

    cfg = _make_test_settings(tmp_path)
    ann_dir = cfg.antigravity_app_data_dir / "annotations"
    ann_dir.mkdir(parents=True, exist_ok=True)

    cid = "conv-sync-demo"
    cid_archived = "conv-sync-arch"
    now_ts = time.time()

    # Seed transcript for conv-sync-demo finished at (now_ts - 2.0)
    tr_dir = cfg.brain_dir / cid / ".system_generated" / "logs"
    tr_dir.mkdir(parents=True, exist_ok=True)
    tr_file = tr_dir / "transcript.jsonl"
    tr_file.write_text(
        json.dumps(
            {
                "step_index": 0,
                "source": "ASSISTANT",
                "type": "RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-06T01:00:00Z",
                "content": "桌面端已完成任务。",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    reply_mtime = now_ts - 2.0
    os.utime(tr_file, (reply_mtime, reply_mtime))

    # Desktop last viewed 60s BEFORE reply finished -> must remain UNREAD
    old_sec = int(reply_mtime - 60)
    (ann_dir / f"{cid}.pbtxt").write_text(
        f'title:"Demo Sync"  last_user_view_time:{{seconds:{old_sec}  nanos:120000000}}\n',
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Stop hook creates an unread notification with sub-second created_at_ts
        stop_res = client.post(
            "/api/hooks/stop",
            json={"conversation_id": cid, "termination_reason": "NO_TOOL_CALL"},
        )
        assert stop_res.status_code == 200
        note = stop_res.json()["notification"]
        note_id = note["id"]
        assert abs(note["created_at_ts"] - reply_mtime) < 0.05

        # 2. Prefetching steps with mark_read=false (e.g. touch-scrolling HomeView) must NOT clear unread
        prefetch_res = client.get(
            f"/api/conversations/{cid}/steps?after_step=-1&limit=60&include_full=true&mark_read=false",
            headers=headers,
        )
        assert prefetch_res.status_code == 200
        pending = client.get("/api/events/pending", headers=headers).json()
        assert pending["unread_count"] == 1
        assert pending["notifications"][0]["id"] == note_id

        # 3. Simulate clicking the conversation on Mac Desktop (updates last_user_view_time >= reply_mtime)
        #    The 0.5s background watcher must automatically mark it read AND push notifications_read!
        sub_q = app.state.events.subscribe()
        try:
            viewed_sec = int(reply_mtime) + 5
            (ann_dir / f"{cid}.pbtxt").write_text(
                f'title:"Demo Sync"  last_user_view_time:{{seconds:{viewed_sec}  nanos:480000000}}\n',
                encoding="utf-8",
            )
            cleared_in_bg = False
            for _ in range(20):
                if not app.state.events.has_unread:
                    cleared_in_bg = True
                    break
                time.sleep(0.1)
            assert cleared_in_bg is True
            sse_msg = sub_q.get_nowait()
            assert sse_msg["event"] == "notifications_read"
            assert note_id in sse_msg["data"]["ids"]
        finally:
            app.state.events.unsubscribe(sub_q)
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0

        # 4. If Desktop ALREADY viewed at/after transcript mtime when Stop hook fires, skip phantom unread
        stop_again = client.post(
            "/api/hooks/stop",
            json={"conversation_id": cid, "termination_reason": "NO_TOOL_CALL"},
        )
        assert stop_again.status_code == 200
        assert stop_again.json().get("skipped") == "desktop_already_read"
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0

        # 5. Archiving a conversation on Desktop also clears stale unread automatically
        app.state.events.push_notification(
            conversation_id=cid_archived,
            title="Archived Chat",
            project_name="Demo",
            snippet="done",
            created_at_ts=now_ts - 10.0,
        )
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 1
        arch_sec = int(now_ts) + 1
        (ann_dir / f"{cid_archived}.pbtxt").write_text(
            f'title:"Archived Chat"  archived:true  archival_status_timestamp:{{seconds:{arch_sec}  nanos:0}}\n',
            encoding="utf-8",
        )
        assert client.get("/api/events/pending", headers=headers).json()["unread_count"] == 0


def test_mobile_stop_dual_brake_reattach_and_missing_asset_404(tmp_path: Path, monkeypatch) -> None:
    """Verify:
    1. POST /api/conversations/{id}/stop arms <2ms PreToolUse hard-brake, sets RUN_STATE_CANCELLING,
       survives immediate PreInvocation echo (<4s), and clears on Stop(fully_idle=True) or new message.
    2. POST /api/attachments/reattach zero-copy restores authorized attachments and skips unauthorized paths.
    3. Missing /assets/*.js returns HTTP 404 (never 200 text/html SPA fallback) so SW/lazy chunks never poison.
    """
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.setattr("app.main.is_localhost_request", lambda _req: True)

    cfg = _make_test_settings(tmp_path)
    proj_dir = tmp_path / "proj_stop_demo"
    proj_dir.mkdir(parents=True, exist_ok=True)
    sample_pdf = proj_dir / "paper.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n")
    outside_secret = tmp_path / "outside_secret.pdf"
    outside_secret.write_bytes(b"%PDF-1.4\nsecret\n")

    cfg.projects_dir.mkdir(parents=True, exist_ok=True)
    (cfg.projects_dir / "proj-stop.json").write_text(
        json.dumps(
            {
                "id": "proj-stop",
                "name": "StopDemo",
                "projectResources": {"resources": [{"folderUri": f"file://{proj_dir}"}]},
            }
        ),
        encoding="utf-8",
    )

    app = create_app(cfg)

    stop_signals: list[str] = []

    async def fake_send_stop_signal(cid: str):
        stop_signals.append(cid)
        return {"ok": True, "cid": cid}

    async def fake_send_message(cid: str, prompt: str, title: str | None = None, model: str | None = None):
        return {"ok": True, "cid": cid, "prompt": prompt}

    monkeypatch.setattr(app.state.bridge, "send_stop_signal", fake_send_stop_signal)
    monkeypatch.setattr(app.state.bridge, "send_message", fake_send_message)

    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        cid = "conv-stop-demo"
        app.state.store.merge_live_conversations(
            [
                {
                    "id": cid,
                    "metadata": {"projectId": "proj-stop", "createTime": "2026-12-06T03:00:00Z"},
                    "annotations": {"title": "停止与重编验证"},
                    "state": {"runState": "RUN_STATE_RUNNING", "updateTime": "2026-12-06T03:00:00Z"},
                }
            ]
        )

        # 1. Dual-brake Stop endpoint
        stop_resp = client.post(f"/api/conversations/{cid}/stop", headers=headers)
        assert stop_resp.status_code == 200
        stop_body = stop_resp.json()
        assert stop_body["ok"] is True
        assert stop_body["stop_requested"] is True
        assert stop_body["signal_sent"] is True
        assert stop_signals == [cid]
        assert app.state.store.get_conversation(cid)["run_state"] == "RUN_STATE_CANCELLING"

        # Localhost fast stop-status check (<2ms)
        st_check = client.get(f"/api/hooks/stop-status/{cid}")
        assert st_check.status_code == 200
        assert st_check.json()["stop_requested"] is True

        # PreToolUse hook must immediately deny ANY tool call while stop is armed
        deny_resp = client.post(
            "/api/hooks/pre-tool",
            json={
                "conversation_id": cid,
                "tool_name": "write_file",
                "tool_input": {"Path": str(proj_dir / "foo.txt")},
            },
        )
        assert deny_resp.status_code == 200
        assert deny_resp.json()["decision"] == "deny"
        assert deny_resp.json()["mode"] == "mobile_stopped"

        # Immediate PreInvocation echo from our own stop signal (<4s) must NOT clear the stop brake
        act_echo = client.post(
            "/api/hooks/activity",
            json={"conversation_id": cid, "event": "pre_invocation", "invocation_num": 3},
        )
        assert act_echo.status_code == 200
        assert client.get(f"/api/hooks/stop-status/{cid}").json()["stop_requested"] is True

        # Stop hook (fully_idle=True) clears the stop flag cleanly
        idle_hook = client.post(
            "/api/hooks/stop",
            json={"conversation_id": cid, "fully_idle": True},
        )
        assert idle_hook.status_code == 200
        assert client.get(f"/api/hooks/stop-status/{cid}").json()["stop_requested"] is False

        # Sending a new mobile message also clears an armed stop flag immediately
        client.post(f"/api/conversations/{cid}/stop", headers=headers)
        assert client.get(f"/api/hooks/stop-status/{cid}").json()["stop_requested"] is True
        msg_resp = client.post(
            f"/api/conversations/{cid}/messages",
            headers=headers,
            json={"content": "改一下需求继续"},
        )
        assert msg_resp.status_code == 200
        assert client.get(f"/api/hooks/stop-status/{cid}").json()["stop_requested"] is False

        # 2. Zero-upload attachment reattach for Re-edit
        re_resp = client.post(
            "/api/attachments/reattach",
            headers=headers,
            json={
                "paths": [str(sample_pdf), str(outside_secret)],
                "conversation_id": cid,
                "project_id": "proj-stop",
            },
        )
        assert re_resp.status_code == 200
        re_data = re_resp.json()
        assert len(re_data["attachments"]) == 1
        att = re_data["attachments"][0]
        assert att["filename"] == "paper.pdf"
        assert att["stored_path"] == str(sample_pdf.resolve())
        assert att["mime_type"] == "application/pdf"
        assert att["size_bytes"] == sample_pdf.stat().st_size
        assert str(outside_secret) in re_data["skipped"]

        # 3. Missing hashed JS chunk under /assets/ MUST return 404 (never 200 index.html)
        missing_chunk = client.get("/assets/MediaPreviewSheet-STALE999.js")
        assert missing_chunk.status_code == 404
        assert "text/html" not in (missing_chunk.headers.get("content-type") or "")


def test_gitfolder_project_and_truncated_transcript_pdf_md_auth(tmp_path: Path, monkeypatch) -> None:
    """Verify the two root causes of false 403 on PDF & Markdown links:
    1. Antigravity gitFolder projectResources schema (`{"gitFolder": {"folderUri": ...}}`) is indexed.
    2. Long assistant replies truncated in compact `transcript.jsonl` still authorize PDF & MD links
       by scanning full `transcript_full.jsonl` without the 500-step cap.
    """
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)

    cfg = _make_test_settings(tmp_path)
    git_proj_dir = tmp_path / "Demo Workspace" / "demo_git_project"
    git_proj_dir.mkdir(parents=True, exist_ok=True)
    proj_pdf = git_proj_dir / "demo_report.pdf"
    proj_pdf.write_bytes(b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n")
    proj_md = git_proj_dir / "project_notes.md"
    proj_md.write_text("# Demo Notes\n\n实测通过。\n", encoding="utf-8")

    # External cross-project files only cited in the truncated tail of a long reply in transcript_full.jsonl
    cross_dir = tmp_path / "CrossFolder"
    cross_dir.mkdir(parents=True, exist_ok=True)
    cross_pdf = cross_dir / "跨目录报告.pdf"
    cross_pdf.write_bytes(b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n")
    cross_md = cross_dir / "跨目录笔记.md"
    cross_md.write_text("# 跨目录笔记\n\n全文可见。\n", encoding="utf-8")

    cfg.projects_dir.mkdir(parents=True, exist_ok=True)
    (cfg.projects_dir / "proj-gitfolder.json").write_text(
        json.dumps(
            {
                "id": "proj-gitfolder",
                "name": "DemoGitProject",
                "projectResources": {
                    "resources": [
                        {
                            "gitFolder": {
                                "folderUri": f"file://{git_proj_dir.as_posix().replace(' ', '%20')}",
                                "defaultBranch": "main",
                            }
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    cid_cross = "conv-truncated-refs"
    logs_dir = cfg.brain_dir / cid_cross / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    # Compact transcript.jsonl truncates content BEFORE the PDF/MD links appear!
    (logs_dir / "transcript.jsonl").write_text(
        json.dumps(
            {
                "step_index": 0,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "truncated_fields": ["content"],
                "content": "前面是很长的清单，末尾链接在 compact 日志里被截断了...",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    # Full transcript_full.jsonl contains the complete reply with PDF & MD file:// links
    (logs_dir / "transcript_full.jsonl").write_text(
        json.dumps(
            {
                "step_index": 0,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "content": (
                    "完整交付清单：\n"
                    f"- [跨目录报告.pdf](file://{cross_pdf.as_posix()})\n"
                    f"- [跨目录笔记.md](file://{cross_md.as_posix()})\n"
                ),
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    app = create_app(cfg)
    with TestClient(app) as client:
        pin = app.state.auth.get_active_pairing()["pin"]
        token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. gitFolder project populates primary_folder & authorizes PDF + MD in fast path
        proj = app.state.store.get_project("proj-gitfolder")
        assert proj is not None
        assert proj["primary_folder"] == str(git_proj_dir)

        r_pdf = client.get(
            "/api/files/info",
            params={"path": f"file://{proj_pdf.as_posix().replace(' ', '%20')}", "project_id": "proj-gitfolder"},
            headers=headers,
        )
        assert r_pdf.status_code == 200
        assert r_pdf.json()["kind"] == "pdf"

        r_md = client.get(
            "/api/files/content",
            params={"path": f"file://{proj_md.as_posix().replace(' ', '%20')}", "project_id": "proj-gitfolder"},
            headers=headers,
        )
        assert r_md.status_code == 200
        assert "实测通过" in r_md.json()["content"]

        # 2. Folderless conversation with truncated compact transcript still authorizes PDF & MD from transcript_full.jsonl
        r_cross_pdf = client.get(
            "/api/files/info",
            params={"path": f"file://{cross_pdf.as_posix()}", "conversation_id": cid_cross},
            headers=headers,
        )
        assert r_cross_pdf.status_code == 200
        assert r_cross_pdf.json()["name"] == "跨目录报告.pdf"

        r_cross_md = client.get(
            "/api/files/content",
            params={"path": f"file://{cross_md.as_posix()}", "conversation_id": cid_cross},
            headers=headers,
        )
        assert r_cross_md.status_code == 200
        assert "全文可见" in r_cross_md.json()["content"]











