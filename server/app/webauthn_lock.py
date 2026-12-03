"""WebAuthn platform authenticator manager for iPhone Face ID / Touch ID app lock."""

from __future__ import annotations

import json
import os
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from fastapi import HTTPException, Request
import webauthn
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, options_to_json
from webauthn.helpers.structs import (
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)


def resolve_webauthn_rp(request: Request) -> tuple[str, str]:
    """Derive exact (rp_id, expected_origin) behind Cloudflare Tunnel or direct HTTPS."""
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin:
        parsed = urllib.parse.urlparse(origin)
        if parsed.hostname:
            return parsed.hostname.lower(), origin

    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or "localhost"
    ).strip()
    hostname = host.split(":", 1)[0].lower()
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").strip()
    return hostname, f"{proto}://{host}"


class FaceIdLockManager:
    """Stores per-device WebAuthn Face ID public keys and verifies platform assertions."""

    CHALLENGE_TTL_SEC = 180

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self._state: dict[str, Any] = self._load_or_init()
        # In-memory short-lived challenges: key = f"{kind}:{device_id}:{rp_id}"
        self._challenges: dict[str, tuple[bytes, float]] = {}

    def _load_or_init(self) -> dict[str, Any]:
        if self.store_path.exists():
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("credentials"), list):
                    return data
            except Exception:
                pass
        return {"credentials": []}

    def _save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.store_path)

    def _creds_for(self, device_id: str, rp_id: str) -> list[dict[str, Any]]:
        return [
            c
            for c in self._state.get("credentials", [])
            if c.get("device_id") == device_id and c.get("rp_id") == rp_id
        ]

    def status(self, device_id: str, rp_id: str) -> dict[str, Any]:
        creds = self._creds_for(device_id, rp_id)
        return {
            "enabled": len(creds) > 0,
            "credential_count": len(creds),
            "credential_ids": [c["credential_id"] for c in creds],
            "rp_id": rp_id,
        }

    def begin_register(self, *, device_id: str, device_name: str, rp_id: str) -> dict[str, Any]:
        challenge = secrets.token_bytes(32)
        existing = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(c["credential_id"]))
            for c in self._creds_for(device_id, rp_id)
        ]
        options = webauthn.generate_registration_options(
            rp_id=rp_id,
            rp_name="Antigravity 手机遥控台",
            user_id=device_id.encode("utf-8"),
            user_name=device_name or "iPhone",
            user_display_name=device_name or "iPhone",
            challenge=challenge,
            timeout=60000,
            exclude_credentials=existing,
            authenticator_selection=AuthenticatorSelectionCriteria(
                authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                user_verification=UserVerificationRequirement.REQUIRED,
                resident_key=ResidentKeyRequirement.PREFERRED,
            ),
        )
        self._challenges[f"reg:{device_id}:{rp_id}"] = (challenge, time.time() + self.CHALLENGE_TTL_SEC)
        return json.loads(options_to_json(options))

    def finish_register(
        self,
        *,
        device_id: str,
        device_name: str,
        rp_id: str,
        origin: str,
        credential: dict[str, Any],
    ) -> dict[str, Any]:
        key = f"reg:{device_id}:{rp_id}"
        entry = self._challenges.pop(key, None)
        if not entry or entry[1] < time.time():
            raise HTTPException(status_code=400, detail="Face ID 注册会话已过期，请重试")

        expected_challenge = entry[0]
        try:
            verified = webauthn.verify_registration_response(
                credential=credential,
                expected_challenge=expected_challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                require_user_verification=True,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Face ID 绑定校验失败：{exc}")

        cred_id_b64 = bytes_to_base64url(verified.credential_id)
        pub_key_b64 = bytes_to_base64url(verified.credential_public_key)

        creds = self._state.setdefault("credentials", [])
        creds[:] = [
            c
            for c in creds
            if not (c.get("credential_id") == cred_id_b64 and c.get("rp_id") == rp_id)
        ]
        creds.append(
            {
                "credential_id": cred_id_b64,
                "public_key": pub_key_b64,
                "sign_count": int(verified.sign_count or 0),
                "device_id": device_id,
                "device_name": device_name,
                "rp_id": rp_id,
                "created_at": int(time.time()),
            }
        )
        self._save()
        return {"ok": True, "enabled": True, "credential_id": cred_id_b64, "rp_id": rp_id}

    def begin_auth(self, *, device_id: str, rp_id: str) -> dict[str, Any]:
        creds = self._creds_for(device_id, rp_id)
        if not creds:
            raise HTTPException(status_code=404, detail="当前设备尚未启用 Face ID 锁")

        challenge = secrets.token_bytes(32)
        allow_creds = [
            PublicKeyCredentialDescriptor(
                id=base64url_to_bytes(c["credential_id"]),
                transports=[AuthenticatorTransport.INTERNAL],
            )
            for c in creds
        ]
        options = webauthn.generate_authentication_options(
            rp_id=rp_id,
            challenge=challenge,
            timeout=60000,
            allow_credentials=allow_creds,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        self._challenges[f"auth:{device_id}:{rp_id}"] = (challenge, time.time() + self.CHALLENGE_TTL_SEC)
        return json.loads(options_to_json(options))

    def finish_auth(
        self,
        *,
        device_id: str,
        rp_id: str,
        origin: str,
        credential: dict[str, Any],
    ) -> dict[str, Any]:
        key = f"auth:{device_id}:{rp_id}"
        entry = self._challenges.pop(key, None)
        if not entry or entry[1] < time.time():
            raise HTTPException(status_code=400, detail="Face ID 解锁挑战已过期，请重试")

        expected_challenge = entry[0]
        raw_id = str(credential.get("id") or credential.get("rawId") or "")
        creds = self._creds_for(device_id, rp_id)
        matched: Optional[dict[str, Any]] = None
        for c in creds:
            if c.get("credential_id") == raw_id:
                matched = c
                break
        if not matched and len(creds) == 1:
            matched = creds[0]
        if not matched:
            raise HTTPException(status_code=404, detail="未匹配到本机 Face ID 凭证")

        try:
            verified = webauthn.verify_authentication_response(
                credential=credential,
                expected_challenge=expected_challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                credential_public_key=base64url_to_bytes(matched["public_key"]),
                credential_current_sign_count=int(matched.get("sign_count", 0)),
                require_user_verification=True,
            )
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Face ID 验证未通过：{exc}")

        matched["sign_count"] = int(verified.new_sign_count or matched.get("sign_count", 0))
        matched["last_used_at"] = int(time.time())
        self._save()
        return {"ok": True, "verified_at": int(time.time())}

    def disable(self, *, device_id: str, rp_id: str) -> dict[str, Any]:
        creds = self._state.setdefault("credentials", [])
        before = len(creds)
        creds[:] = [
            c
            for c in creds
            if not (c.get("device_id") == device_id and c.get("rp_id") == rp_id)
        ]
        removed = before - len(creds)
        if removed:
            self._save()
        return {"ok": True, "enabled": False, "removed": removed}
