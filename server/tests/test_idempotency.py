"""Idempotency regression tests for Antigravity Mobile Bridge write endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.adapters.desktop_bridge import DesktopBridgeError
from app.config import Settings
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


def _pair_headers(client: TestClient, app) -> dict[str, str]:
    pin = app.state.auth.get_active_pairing()["pin"]
    token = client.post("/api/auth/pair", json={"pin": pin, "device_name": "iPhone"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_create_conversation_idempotent_by_client_id_and_header(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    app = create_app(_make_test_settings(tmp_path))

    calls: list[str] = []

    async def fake_create_conv(*, prompt_text: str, project_id=None, title=None, model=None):
        calls.append(prompt_text)
        return {
            "id": f"conv-{len(calls)}",
            "title": title or "New Chat",
            "project_id": project_id or "",
            "run_state": "RUN_STATE_RUNNING",
        }

    monkeypatch.setattr(app.state.bridge, "create_conversation", fake_create_conv)

    with TestClient(app) as client:
        headers = _pair_headers(client, app)

        r1 = client.post(
            "/api/conversations",
            headers=headers,
            json={"prompt": "第一条指令", "client_id": "new-123"},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["conversation"]["id"] == "conv-1"
        assert d1.get("deduplicated") is None

        # Replay via same body client_id
        r2 = client.post(
            "/api/conversations",
            headers=headers,
            json={"prompt": "第一条指令", "client_id": "new-123"},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["conversation"]["id"] == "conv-1"
        assert d2["deduplicated"] is True

        # Replay via Idempotency-Key header even without body client_id
        r3 = client.post(
            "/api/conversations",
            headers={**headers, "Idempotency-Key": "new-123"},
            json={"prompt": "第一条指令"},
        )
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["conversation"]["id"] == "conv-1"
        assert d3["deduplicated"] is True
        assert len(calls) == 1


def test_send_message_idempotent_deduplicates_bridge_call(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    app = create_app(_make_test_settings(tmp_path))

    sent_calls: list[dict] = []

    async def fake_send_message(conversation_id: str, prompt_text: str, *, title=None, model=None):
        sent_calls.append({"cid": conversation_id, "prompt": prompt_text})
        return {"ok": True, "conversation_id": conversation_id}

    monkeypatch.setattr(app.state.bridge, "send_message", fake_send_message)

    with TestClient(app) as client:
        headers = _pair_headers(client, app)

        r1 = client.post(
            "/api/conversations/conv-abc/messages",
            headers={**headers, "Idempotency-Key": "opt-1"},
            json={"content": "检查进度", "client_id": "opt-1"},
        )
        assert r1.status_code == 200
        assert r1.json()["ok"] is True
        assert r1.json().get("deduplicated") is None

        r2 = client.post(
            "/api/conversations/conv-abc/messages",
            headers={**headers, "Idempotency-Key": "opt-1"},
            json={"content": "检查进度", "client_id": "opt-1"},
        )
        assert r2.status_code == 200
        assert r2.json()["ok"] is True
        assert r2.json()["deduplicated"] is True
        assert len(sent_calls) == 1


def test_failed_bridge_call_is_not_cached_and_can_retry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    app = create_app(_make_test_settings(tmp_path))

    attempts = 0

    async def flaky_send_message(conversation_id: str, prompt_text: str, *, title=None, model=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise DesktopBridgeError("temporary bridge timeout")
        return {"ok": True, "conversation_id": conversation_id}

    monkeypatch.setattr(app.state.bridge, "send_message", flaky_send_message)

    with TestClient(app) as client:
        headers = _pair_headers(client, app)

        r1 = client.post(
            "/api/conversations/conv-retry/messages",
            headers={**headers, "Idempotency-Key": "opt-retry-1"},
            json={"content": "重试测试", "client_id": "opt-retry-1"},
        )
        assert r1.status_code == 502

        r2 = client.post(
            "/api/conversations/conv-retry/messages",
            headers={**headers, "Idempotency-Key": "opt-retry-1"},
            json={"content": "重试测试", "client_id": "opt-retry-1"},
        )
        assert r2.status_code == 200
        assert r2.json()["ok"] is True
        assert r2.json().get("deduplicated") is None
        assert attempts == 2


def test_requests_without_key_pass_through_normally(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    app = create_app(_make_test_settings(tmp_path))

    calls = 0

    async def fake_send_message(conversation_id: str, prompt_text: str, *, title=None, model=None):
        nonlocal calls
        calls += 1
        return {"ok": True, "seq": calls}

    monkeypatch.setattr(app.state.bridge, "send_message", fake_send_message)

    with TestClient(app) as client:
        headers = _pair_headers(client, app)

        r1 = client.post(
            "/api/conversations/conv-legacy/messages",
            headers=headers,
            json={"content": "无键连续请求"},
        )
        r2 = client.post(
            "/api/conversations/conv-legacy/messages",
            headers=headers,
            json={"content": "无键连续请求"},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json()["bridge_result"]["seq"] == 1
        assert r2.json()["bridge_result"]["seq"] == 2
        assert calls == 2
