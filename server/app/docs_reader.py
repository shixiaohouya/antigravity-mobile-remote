"""Secure read-only text & Markdown file reader for mobile preview & one-tap copy."""

from __future__ import annotations

import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Optional

from fastapi import HTTPException

from app.config import Settings

MAX_TEXT_READ_BYTES = 1_500_000  # 1.5 MB max for mobile preview & copy

ALLOWED_TEXT_EXTENSIONS = {
    ".md", ".markdown", ".mdx", ".txt", ".rst", ".org",
    ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".html", ".htm", ".css", ".scss", ".svg", ".xml",
    ".sh", ".bash", ".zsh", ".fish",
    ".sql", ".csv", ".tsv", ".log",
    ".swift", ".go", ".rs", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".tex", ".bib", ".r", ".rmd",
}

FORBIDDEN_BASENAMES = {
    "auth.json",
    "vapid.json",
    "webpush.json",
    "webauthn.json",
    "runtime_ls.json",
    "tunnel.env",
    ".privacy-blocklist.txt",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "known_hosts",
}

FORBIDDEN_SUFFIXES = {".env", ".pem", ".key", ".p12", ".pfx", ".db", ".sqlite", ".sqlite3"}


def normalize_requested_path(raw_path: str) -> Path:
    """Accept either a plain POSIX path or a `file:///...#L10-L20` link and return resolved Path."""
    s = (raw_path or "").strip()
    if not s:
        raise HTTPException(status_code=400, detail="文件路径不能为空")

    if s.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        s = urllib.parse.unquote(parsed.path or "")
    else:
        # Strip optional `#L10-L20` line range suffix
        if "#" in s:
            s = s.split("#", 1)[0]
        if "%20" in s or "%" in s:
            unquoted = urllib.parse.unquote(s)
            if Path(unquoted).exists() and not Path(s).exists():
                s = unquoted

    return Path(s).expanduser().resolve()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        pass
    # macOS APFS Unicode NFC/NFD normalization resilience
    c_nfc = unicodedata.normalize("NFC", str(child))
    p_nfc = unicodedata.normalize("NFC", str(parent)).rstrip("/")
    return c_nfc == p_nfc or c_nfc.startswith(p_nfc + "/")


def _is_forbidden_secret(path: Path) -> bool:
    name_lower = path.name.lower()
    if name_lower in FORBIDDEN_BASENAMES:
        return True
    if name_lower.startswith(".env") and not name_lower.endswith(".example"):
        return True
    if path.suffix.lower() in FORBIDDEN_SUFFIXES and not name_lower.endswith(".example"):
        return True
    if "/.ssh/" in str(path):
        return True
    return False


def resolve_authorized_path(
    raw_path: str,
    *,
    settings: Settings,
    conversation_id: str = "",
    project_folders: Optional[Iterable[str]] = None,
    allowed_exact_paths: Optional[Iterable[str]] = None,
    allow_rules_skills_md: bool = False,
    allow_mobile_inbox: bool = True,
) -> Path:
    """Resolve and authorize a local file path against the conversation/project whitelist."""
    resolved = normalize_requested_path(raw_path)

    if _is_forbidden_secret(resolved):
        raise HTTPException(status_code=403, detail="出于安全限制，不允许读取密钥或私密配置文件")

    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail="文件不存在或已被移动")

    allowed_roots: list[Path] = []
    if conversation_id:
        allowed_roots.append((settings.brain_dir / conversation_id).resolve())
    for folder in project_folders or []:
        if folder:
            try:
                allowed_roots.append(Path(folder).expanduser().resolve())
            except Exception:
                pass
    if allow_mobile_inbox:
        allowed_roots.append(settings.fallback_inbox_dir.resolve())
    ext = resolved.suffix.lower()
    if allow_rules_skills_md and ext in (".md", ".markdown"):
        allowed_roots.append((settings.antigravity_config_dir / "rules").resolve())
        allowed_roots.append((settings.antigravity_config_dir / "skills").resolve())

    exact_set: set[Path] = set()
    exact_nfc_set: set[str] = set()
    for ep in allowed_exact_paths or []:
        if ep:
            try:
                p_res = Path(ep).expanduser().resolve()
                exact_set.add(p_res)
                exact_nfc_set.add(unicodedata.normalize("NFC", str(p_res)))
            except Exception:
                pass

    resolved_str = str(resolved)
    resolved_nfc = unicodedata.normalize("NFC", resolved_str)
    in_mobile_inbox = allow_mobile_inbox and (
        "/.mobile-inbox/" in resolved_str
        or (
            _is_within(resolved, settings.brain_dir.resolve())
            and "/.user_uploaded/" in resolved_str
        )
    )
    authorized = (
        resolved in exact_set
        or resolved_nfc in exact_nfc_set
        or in_mobile_inbox
        or any(_is_within(resolved, root) for root in allowed_roots)
    )
    if not authorized:
        raise HTTPException(status_code=403, detail="该文件不在当前会话可访问范围内")

    return resolved


def read_safe_document(
    raw_path: str,
    *,
    settings: Settings,
    conversation_id: str = "",
    project_folders: Optional[Iterable[str]] = None,
    allowed_exact_paths: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """Read a whitelisted Markdown/text document associated with a conversation safely."""
    resolved = resolve_authorized_path(
        raw_path,
        settings=settings,
        conversation_id=conversation_id,
        project_folders=project_folders,
        allowed_exact_paths=allowed_exact_paths,
        allow_rules_skills_md=True,
        allow_mobile_inbox=True,
    )

    ext = resolved.suffix.lower()
    if ext and ext not in ALLOWED_TEXT_EXTENSIONS and not resolved.name.lower().endswith(".example"):
        raise HTTPException(status_code=415, detail=f"暂不支持在线预览该文件类型：{ext}")

    size = resolved.stat().st_size
    truncated = size > MAX_TEXT_READ_BYTES
    with resolved.open("rb") as fp:
        raw_bytes = fp.read(MAX_TEXT_READ_BYTES)

    # Reject obvious binary blobs
    if b"\x00" in raw_bytes[:4096]:
        raise HTTPException(status_code=415, detail="该文件为二进制文件，不支持文本复制")

    content = raw_bytes.decode("utf-8", errors="replace")
    return {
        "path": str(resolved),
        "name": resolved.name,
        "ext": ext,
        "is_markdown": ext in (".md", ".markdown", ".mdx"),
        "size_bytes": size,
        "truncated": truncated,
        "content": content,
    }
