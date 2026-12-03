"""Configuration and runtime discovery for Antigravity Mobile Bridge."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SERVER_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SERVER_ROOT.parent


def _read_scutil_local_hostname() -> str:
    try:
        out = subprocess.check_output(
            ["/usr/sbin/scutil", "--get", "LocalHostName"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        if out:
            return out
    except Exception:
        pass
    return socket.gethostname().removesuffix(".local")


def _is_usable_lan_ip(ip: str) -> bool:
    if not ip or ip.startswith("127.") or ip.startswith("169.254."):
        return False
    # Exclude Clash/Mihomo/TUN virtual proxy range (198.18.0.0/15)
    if ip.startswith("198.18.") or ip.startswith("198.19."):
        return False
    return True


def detect_lan_ipv4() -> Optional[str]:
    """Detect current primary LAN IPv4 address without making external requests."""
    for iface in ("en0", "en1"):
        try:
            ip = subprocess.check_output(
                ["/usr/sbin/ipconfig", "getifaddr", iface],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            ).strip()
            if _is_usable_lan_ip(ip):
                return ip
        except Exception:
            continue
    # Fallback via UDP route lookup (does not transmit packets)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 80))
            ip = s.getsockname()[0]
            if _is_usable_lan_ip(ip):
                return ip
    except Exception:
        pass
    return None


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    db_path: Path
    auth_path: Path
    runtime_ls_path: Path
    fallback_inbox_dir: Path
    thumbs_dir: Path
    antigravity_app_data_dir: Path
    antigravity_config_dir: Path
    projects_dir: Path
    brain_dir: Path
    agentapi_bin: str
    agy_bin: str
    local_hostname: str

    @property
    def bonjour_host(self) -> str:
        return f"{self.local_hostname}.local"

    def get_ls_credentials(self) -> tuple[Optional[str], Optional[str]]:
        """Resolve live Antigravity Language Server address and CSRF token.

        Priority:
        1. Explicit environment variables (Sidecar / agent shell)
        2. Runtime bridge file updated by Hooks or Sidecar launcher
        """
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if addr and token:
            return addr, token

        if self.runtime_ls_path.exists():
            try:
                payload = json.loads(self.runtime_ls_path.read_text(encoding="utf-8"))
                addr = str(payload.get("ls_address", "")).strip()
                token = str(payload.get("csrf_token", "")).strip()
                if addr and token:
                    return addr, token
            except Exception:
                pass
        return None, None

    def save_ls_credentials(self, ls_address: str, csrf_token: str) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {"ls_address": ls_address.strip(), "csrf_token": csrf_token.strip()}
        tmp = self.runtime_ls_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.runtime_ls_path)


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("AGY_MOBILE_DATA_DIR", str(SERVER_ROOT / "data"))).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir = data_dir / "thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    fallback_inbox_dir = data_dir / "mobile-inbox"
    fallback_inbox_dir.mkdir(parents=True, exist_ok=True)

    app_data_dir = Path(
        os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "~/.gemini/antigravity")
    ).expanduser()
    config_dir = Path(
        os.environ.get("ANTIGRAVITY_CONFIG_DIR", "~/.gemini/config")
    ).expanduser()

    agentapi_candidate = shutil.which("agentapi")
    if not agentapi_candidate:
        default_agentapi = app_data_dir / "bin" / "agentapi"
        agentapi_candidate = str(default_agentapi) if default_agentapi.exists() else "agentapi"

    agy_candidate = shutil.which("agy")
    if not agy_candidate:
        for cand in (
            Path.home() / ".local" / "bin" / "agy",
            Path("/opt/homebrew/bin/agy"),
            Path("/usr/local/bin/agy"),
            app_data_dir / "bin" / "agy",
        ):
            if cand.exists() and os.access(cand, os.X_OK):
                agy_candidate = str(cand)
                break
    if not agy_candidate:
        agy_candidate = "agy"

    return Settings(
        host=os.environ.get("AGY_MOBILE_HOST", "0.0.0.0"),
        port=int(os.environ.get("AGY_MOBILE_PORT", "8789")),
        data_dir=data_dir,
        db_path=data_dir / "index.db",
        auth_path=data_dir / "auth.json",
        runtime_ls_path=data_dir / "runtime_ls.json",
        fallback_inbox_dir=fallback_inbox_dir,
        thumbs_dir=thumbs_dir,
        antigravity_app_data_dir=app_data_dir,
        antigravity_config_dir=config_dir,
        projects_dir=config_dir / "projects",
        brain_dir=app_data_dir / "brain",
        agentapi_bin=agentapi_candidate,
        agy_bin=agy_candidate,
        local_hostname=_read_scutil_local_hostname(),
    )


def clean_local_env(extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Build subprocess environment immune to proxy hijacking for local loopback calls."""
    env = os.environ.copy()
    existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    must_bypass = ["localhost", "127.0.0.1", "::1", ".local"]
    parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
    for item in must_bypass:
        if item not in parts:
            parts.append(item)
    joined = ",".join(parts)
    env["NO_PROXY"] = joined
    env["no_proxy"] = joined
    if extra:
        env.update(extra)
    return env


def get_context_window_for_model(model: Optional[str], observed_used: int = 0) -> int:
    """Return nominal context window size in tokens for an Antigravity model slug."""
    m = (model or "").lower()
    if "claude" in m:
        base = 200_000
    elif "gemini-4" in m or "gemini-3" in m or "gemini" in m:
        base = 512_000
    else:
        base = 512_000

    if observed_used > base:
        if observed_used <= 512_000:
            return 512_000
        if observed_used <= 1_000_000:
            return 1_000_000
        return 2_000_000
    return base
