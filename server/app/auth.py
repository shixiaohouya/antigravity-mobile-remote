"""Device pairing and Bearer/Header/Query token authentication."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import Header, HTTPException, Query, Request


def _hash_token(raw_token: str, salt: str) -> str:
    return hmac.new(salt.encode("utf-8"), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


class AuthManager:
    """File-backed private device authentication for single-operator Mac gateway."""

    PAIRING_TTL_SECONDS = 600  # 10 minutes

    def __init__(self, auth_path: Path) -> None:
        self.auth_path = auth_path
        self._lock = threading.RLock()
        self._save_lock = threading.Lock()
        self._dirty = False
        self._state: dict[str, Any] = self._load_or_init()

    def _load_or_init(self) -> dict[str, Any]:
        if self.auth_path.exists():
            try:
                data = json.loads(self.auth_path.read_text(encoding="utf-8"))
                if "salt" in data and "devices" in data:
                    return data
            except Exception:
                pass
        state: dict[str, Any] = {
            "salt": secrets.token_hex(32),
            "devices": {},
            "pairing": None,
        }
        with self._lock:
            self._state = state
            self._rotate_pairing_in_memory_locked()
        self._save()
        return state

    def _snapshot_payload(self, *, only_if_dirty: bool) -> Optional[str]:
        with self._lock:
            if only_if_dirty and not self._dirty:
                return None
            self._dirty = False
            return json.dumps(self._state, ensure_ascii=False, indent=2)

    def _write_payload_atomic(self, payload: str) -> None:
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.auth_path.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.auth_path)

    def _save(self) -> None:
        with self._save_lock:
            payload = self._snapshot_payload(only_if_dirty=False)
            if payload is None:
                return
            try:
                self._write_payload_atomic(payload)
            except Exception:
                with self._lock:
                    self._dirty = True
                raise

    def save_if_dirty(self) -> None:
        with self._save_lock:
            payload = self._snapshot_payload(only_if_dirty=True)
            if payload is None:
                return
            try:
                self._write_payload_atomic(payload)
            except Exception:
                with self._lock:
                    self._dirty = True
                raise

    def _rotate_pairing_in_memory_locked(self) -> dict[str, Any]:
        now = int(time.time())
        pin = f"{secrets.randbelow(1_000_000):06d}"
        qr_secret = secrets.token_urlsafe(24)
        pairing = {
            "pin": pin,
            "qr_secret": qr_secret,
            "created_at": now,
            "expires_at": now + self.PAIRING_TTL_SECONDS,
        }
        self._state["pairing"] = pairing
        return dict(pairing)

    def _refresh_pairing_locked(self) -> dict[str, Any]:
        with self._lock:
            pairing = self._rotate_pairing_in_memory_locked()
        self._save()
        return pairing

    def get_active_pairing(self, force_new: bool = False) -> dict[str, Any]:
        need_save = False
        with self._lock:
            now = int(time.time())
            pairing = self._state.get("pairing")
            if force_new or not pairing or int(pairing.get("expires_at", 0)) <= now:
                pairing = self._rotate_pairing_in_memory_locked()
                need_save = True
            else:
                pairing = dict(pairing)
        if need_save:
            self._save()
        return pairing

    def pair_device(
        self,
        *,
        pin: Optional[str] = None,
        qr_secret: Optional[str] = None,
        device_name: str = "iPhone",
    ) -> dict[str, Any]:
        with self._lock:
            pairing = self._state.get("pairing")
            now = int(time.time())
            if not pairing or int(pairing.get("expires_at", 0)) <= now:
                raise HTTPException(status_code=401, detail="配对码已过期，请在 Mac 端刷新配对二维码")

            matched = False
            if qr_secret and hmac.compare_digest(qr_secret.strip(), str(pairing["qr_secret"])):
                matched = True
            elif pin and hmac.compare_digest(pin.strip(), str(pairing["pin"])):
                matched = True

            if not matched:
                raise HTTPException(status_code=401, detail="配对码或二维码无效")

            device_id = str(uuid.uuid4())
            raw_token = f"agy_{secrets.token_urlsafe(36)}"
            token_hash = _hash_token(raw_token, self._state["salt"])
            clean_name = (device_name or "iPhone").strip()[:64] or "iPhone"

            self._state["devices"][device_id] = {
                "device_id": device_id,
                "name": clean_name,
                "token_hash": token_hash,
                "created_at": now,
                "last_seen_at": now,
                "revoked": False,
            }
            # Rotate pairing credentials atomically after each successful pair
            self._rotate_pairing_in_memory_locked()
        self._save()
        return {
            "device_id": device_id,
            "name": clean_name,
            "token": raw_token,
            "created_at": now,
        }

    def verify_token(
        self, raw_token: Optional[str], *, defer_save: bool = False
    ) -> Optional[dict[str, Any]]:
        if not raw_token:
            return None
        stripped = raw_token.strip()
        need_sync_save = False
        result: Optional[dict[str, Any]] = None
        with self._lock:
            candidate_hash = _hash_token(stripped, self._state["salt"])
            now = int(time.time())
            for device in self._state.get("devices", {}).values():
                if device.get("revoked"):
                    continue
                if hmac.compare_digest(candidate_hash, str(device.get("token_hash", ""))):
                    # Throttle disk write for last_seen_at updates (every 60s)
                    if now - int(device.get("last_seen_at", 0)) >= 60:
                        device["last_seen_at"] = now
                        if defer_save:
                            self._dirty = True
                        else:
                            need_sync_save = True
                    result = {
                        "device_id": device["device_id"],
                        "name": device["name"],
                        "created_at": device["created_at"],
                        "last_seen_at": device["last_seen_at"],
                    }
                    break
        if need_sync_save:
            self._save()
        return result

    def list_devices(self) -> list[dict[str, Any]]:
        out = []
        with self._lock:
            for device in self._state.get("devices", {}).values():
                if not device.get("revoked"):
                    out.append(
                        {
                            "device_id": device["device_id"],
                            "name": device["name"],
                            "created_at": device["created_at"],
                            "last_seen_at": device["last_seen_at"],
                        }
                    )
        out.sort(key=lambda d: d["last_seen_at"], reverse=True)
        return out

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            device = self._state.get("devices", {}).get(device_id)
            if not device:
                return False
            device["revoked"] = True
        self._save()
        return True

    def revoke_all(self) -> int:
        count = 0
        with self._lock:
            for device in self._state.get("devices", {}).values():
                if not device.get("revoked"):
                    device["revoked"] = True
                    count += 1
        self._save()
        return count

    def verify_active_pin(self, pin: str) -> bool:
        """Verify current 6-digit Mac pairing PIN (used as Face ID emergency unlock fallback)."""
        candidate = (pin or "").strip()
        if not candidate:
            return False
        with self._lock:
            pairing = self._state.get("pairing")
            now = int(time.time())
            if not pairing or int(pairing.get("expires_at", 0)) <= now:
                return False
            return hmac.compare_digest(candidate, str(pairing.get("pin", "")))


def is_localhost_request(request: Request) -> bool:
    client = request.client
    if not client:
        return False
    return client.host in ("127.0.0.1", "::1", "localhost")


def extract_token(
    authorization: Optional[str] = Header(default=None),
    x_agy_token: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if x_agy_token:
        return x_agy_token.strip()
    if token:
        return token.strip()
    return None
