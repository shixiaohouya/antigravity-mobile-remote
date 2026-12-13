"""Configuration and runtime discovery for Antigravity Mobile Bridge."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SERVER_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SERVER_ROOT.parent

_LAN_IP_LOCK = threading.Lock()
_LAN_IP_CACHE: tuple[float, Optional[str]] = (0.0, None)
_LAN_IP_TTL_SEC = 30.0

_LS_CRED_LOCK = threading.Lock()
_LS_CRED_CACHE: dict[str, tuple[int, int, str, str]] = {}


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


def detect_lan_ipv4(*, force_refresh: bool = False) -> Optional[str]:
    """Detect current primary LAN IPv4 address with a 30s TTL cache (avoids 11ms ipconfig forks)."""
    global _LAN_IP_CACHE
    now = time.monotonic()
    if not force_refresh:
        with _LAN_IP_LOCK:
            ts, cached = _LAN_IP_CACHE
            if ts > 0.0 and (now - ts) < _LAN_IP_TTL_SEC:
                return cached

    detected: Optional[str] = None
    for iface in ("en0", "en1"):
        try:
            ip = subprocess.check_output(
                ["/usr/sbin/ipconfig", "getifaddr", iface],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            ).strip()
            if _is_usable_lan_ip(ip):
                detected = ip
                break
        except Exception:
            continue
    if detected is None:
        # Fallback via UDP route lookup (does not transmit packets)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.168.0.1", 80))
                ip = s.getsockname()[0]
                if _is_usable_lan_ip(ip):
                    detected = ip
        except Exception:
            pass
    with _LAN_IP_LOCK:
        _LAN_IP_CACHE = (time.monotonic(), detected)
    return detected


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
    codex_home: Path = Path("~/.codex").expanduser()
    codex_bin: str = "codex"

    def __post_init__(self) -> None:
        # Guard against dataclasses.replace(load_settings(), data_dir=tmp_dir) silently
        # retaining production SERVER_ROOT/data/* paths when callers override root dirs.
        default_data = SERVER_ROOT / "data"
        default_codex = Path("~/.codex").expanduser()
        if self.data_dir != default_data:
            for field_name, leaf in (
                ("db_path", "index.db"),
                ("auth_path", "auth.json"),
                ("runtime_ls_path", "runtime_ls.json"),
                ("fallback_inbox_dir", "mobile-inbox"),
                ("thumbs_dir", "thumbs"),
            ):
                if getattr(self, field_name) == default_data / leaf:
                    object.__setattr__(self, field_name, self.data_dir / leaf)
            if self.codex_home == default_codex:
                object.__setattr__(self, "codex_home", self.data_dir / "codex")
        default_app_data = Path("~/.gemini/antigravity").expanduser()
        if (
            self.antigravity_app_data_dir != default_app_data
            and self.brain_dir == default_app_data / "brain"
        ):
            object.__setattr__(self, "brain_dir", self.antigravity_app_data_dir / "brain")
        default_cfg_dir = Path("~/.gemini/config").expanduser()
        if (
            self.antigravity_config_dir != default_cfg_dir
            and self.projects_dir == default_cfg_dir / "projects"
        ):
            object.__setattr__(self, "projects_dir", self.antigravity_config_dir / "projects")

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

        cache_key = str(self.runtime_ls_path)
        try:
            st = self.runtime_ls_path.stat()
        except OSError:
            with _LS_CRED_LOCK:
                _LS_CRED_CACHE.pop(cache_key, None)
            return None, None

        with _LS_CRED_LOCK:
            cached = _LS_CRED_CACHE.get(cache_key)
            if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return cached[2], cached[3]

        try:
            payload = json.loads(self.runtime_ls_path.read_text(encoding="utf-8"))
            addr = str(payload.get("ls_address", "")).strip()
            token = str(payload.get("csrf_token", "")).strip()
            if addr and token:
                with _LS_CRED_LOCK:
                    _LS_CRED_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, addr, token)
                return addr, token
        except Exception:
            pass
        return None, None

    def save_ls_credentials(self, ls_address: str, csrf_token: str) -> None:
        clean_addr = ls_address.strip()
        clean_tok = csrf_token.strip()
        if not clean_addr or not clean_tok:
            return
        cache_key = str(self.runtime_ls_path)
        # Skip redundant USB SSD write only when on-disk stat still matches cached snapshot
        with _LS_CRED_LOCK:
            cached = _LS_CRED_CACHE.get(cache_key)
            if cached is not None and cached[2] == clean_addr and cached[3] == clean_tok:
                try:
                    st = self.runtime_ls_path.stat()
                    if st.st_mtime_ns == cached[0] and st.st_size == cached[1]:
                        return
                except OSError:
                    _LS_CRED_CACHE.pop(cache_key, None)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            payload = {"ls_address": clean_addr, "csrf_token": clean_tok}
            tmp = self.runtime_ls_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self.runtime_ls_path)
            try:
                st = self.runtime_ls_path.stat()
                _LS_CRED_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, clean_addr, clean_tok)
            except OSError:
                _LS_CRED_CACHE.pop(cache_key, None)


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

    codex_home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    codex_candidate = os.environ.get("CODEX_BIN", "").strip() or shutil.which("codex")
    if not codex_candidate:
        static_candidates = [
            Path.home() / ".local" / "bin" / "codex",
            Path("/opt/homebrew/bin/codex"),
            Path("/usr/local/bin/codex"),
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        ]
        nvm_versions = Path.home() / ".nvm" / "versions" / "node"
        if nvm_versions.is_dir():
            try:
                for ver_dir in sorted(nvm_versions.iterdir(), reverse=True):
                    static_candidates.insert(0, ver_dir / "bin" / "codex")
            except OSError:
                pass
        for cand in static_candidates:
            if cand.exists() and os.access(cand, os.X_OK):
                codex_candidate = str(cand)
                break
    if not codex_candidate:
        codex_candidate = "codex"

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
        codex_home=codex_home,
        codex_bin=codex_candidate,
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
