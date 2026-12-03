"""Native iOS / Web Push (APNs via VAPID) notification manager."""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any, Optional

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

VAPID_SUBJECT = "mailto:antigravity-mobile@users.noreply.github.com"


class WebPushManager:
    """File-backed VAPID keypair + per-device Web Push subscription store (zero third-party relay)."""

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self._state: dict[str, Any] = self._load_or_init()

    def _load_or_init(self) -> dict[str, Any]:
        if self.store_path.exists():
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                if data.get("vapid_private_pem") and data.get("vapid_public_b64"):
                    data.setdefault("subscriptions", {})
                    return data
            except Exception:
                pass

        vapid = Vapid()
        vapid.generate_keys()
        private_pem = vapid.private_pem().decode("utf-8")
        raw_pub = vapid.public_key.public_bytes(
            encoding=Encoding.X962,
            format=PublicFormat.UncompressedPoint,
        )
        public_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")

        state: dict[str, Any] = {
            "vapid_private_pem": private_pem,
            "vapid_public_b64": public_b64,
            "created_at": int(time.time()),
            "subscriptions": {},
        }
        self._state = state
        self._save()
        return state

    def _save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.store_path)

    @property
    def vapid_public_key(self) -> str:
        return str(self._state["vapid_public_b64"])

    def _vapid_instance(self) -> Vapid:
        return Vapid.from_pem(str(self._state["vapid_private_pem"]).encode("utf-8"))

    def subscription_count(self) -> int:
        return len(self._state.get("subscriptions") or {})

    def is_device_subscribed(self, device_id: str, endpoint: Optional[str] = None) -> bool:
        subs = self._state.get("subscriptions") or {}
        if endpoint:
            return endpoint in subs
        return any(s.get("device_id") == device_id for s in subs.values())

    def subscribe(
        self,
        *,
        device_id: str,
        device_name: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        user_agent: str = "",
    ) -> dict[str, Any]:
        ep = endpoint.strip()
        if not ep.startswith("https://"):
            raise ValueError("推送端点必须为 HTTPS 地址")
        subs = self._state.setdefault("subscriptions", {})
        rec = {
            "endpoint": ep,
            "keys": {"p256dh": p256dh.strip(), "auth": auth.strip()},
            "device_id": device_id,
            "device_name": device_name,
            "user_agent": user_agent[:180],
            "updated_at": int(time.time()),
        }
        subs[ep] = rec
        self._save()
        return {"ok": True, "subscription_count": len(subs)}

    def unsubscribe(self, *, device_id: str, endpoint: Optional[str] = None) -> dict[str, Any]:
        subs = self._state.setdefault("subscriptions", {})
        removed = 0
        if endpoint and endpoint in subs:
            subs.pop(endpoint, None)
            removed = 1
        elif not endpoint:
            to_del = [k for k, v in subs.items() if v.get("device_id") == device_id]
            for k in to_del:
                subs.pop(k, None)
                removed += 1
        if removed:
            self._save()
        return {"ok": True, "removed": removed, "subscription_count": len(subs)}

    def send_push(
        self,
        *,
        title: str,
        body: str,
        url: str = "/",
        tag: str = "agy-remote",
        conversation_id: str = "",
        kind: str = "task_done",
        target_device_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Synchronously deliver encrypted Web Push payloads (call via asyncio.to_thread)."""
        subs = dict(self._state.get("subscriptions") or {})
        if not subs:
            return {"sent": 0, "failed": 0, "pruned": 0}

        payload = json.dumps(
            {
                "title": title[:80],
                "body": body[:200],
                "url": url,
                "tag": tag,
                "conversation_id": conversation_id,
                "kind": kind,
                "ts": int(time.time()),
            },
            ensure_ascii=False,
        )
        vapid_key = self._vapid_instance()

        sent = 0
        failed = 0
        pruned_endpoints: list[str] = []
        last_error = ""

        for ep, rec in subs.items():
            if target_device_id and rec.get("device_id") != target_device_id:
                continue
            sub_info = {"endpoint": ep, "keys": rec.get("keys") or {}}
            try:
                webpush(
                    subscription_info=sub_info,
                    data=payload,
                    vapid_private_key=vapid_key,
                    vapid_claims={"sub": VAPID_SUBJECT},
                    ttl=300,
                    timeout=6,
                )
                sent += 1
            except WebPushException as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code in (404, 410):
                    pruned_endpoints.append(ep)
                else:
                    failed += 1
                    last_error = str(exc)[:240]
            except Exception as exc:
                failed += 1
                last_error = str(exc)[:240]

        if pruned_endpoints:
            live_subs = self._state.setdefault("subscriptions", {})
            for ep in pruned_endpoints:
                live_subs.pop(ep, None)
            self._save()

        return {
            "sent": sent,
            "failed": failed,
            "pruned": len(pruned_endpoints),
            "error": last_error,
        }
