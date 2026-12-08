"""Lightweight Mac-side media preview engine: PDF page rasterizer, image/HEIC thumbnails,
HTML relative-asset ticket host, and unified file-kind classification."""

from __future__ import annotations

import functools
import hashlib
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from PIL import Image, ImageOps

from app.docs_reader import ALLOWED_TEXT_EXTENSIONS, _is_forbidden_secret, _is_within
from app.video_stream import (
    find_ffmpeg_bin,
    is_valid_hls_asset_name,
    should_recommend_smooth_video,
)

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".heic", ".heif", ".avif", ".ico",
}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
HTML_EXTS = {".html", ".htm"}
PDF_EXTS = {".pdf"}

_EXTRA_MIMES = {
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".m4a": "audio/mp4",
    ".svg": "image/svg+xml",
    ".mjs": "application/javascript",
    ".cjs": "application/javascript",
    ".wasm": "application/wasm",
    ".json": "application/json",
    ".pdf": "application/pdf",
}

_FILE_URI_RE = re.compile(r"file://[^\s)\"'<>]+", re.IGNORECASE)
_MD_FILE_LINK_RE = re.compile(r"\]\((file://[^)\r\n]+)\)", re.IGNORECASE)
_PDF_PAGES_RE = re.compile(r"^Pages:\s*(\d+)\s*$", re.MULTILINE)
_MAX_PDF_CACHE_FILES = 260
_MAX_MEDIA_THUMB_FILES = 800
_MAX_MEDIA_THUMB_BYTES = 200 * 1024 * 1024  # 200 MB LRU cap on m_/v_/h_ thumbnails
_PDF_PAGE_COUNT_CACHE: dict[tuple[str, int], int] = {}
_PDF_CACHE_LOCK = threading.Lock()
_THUMB_SF_LOCK = threading.Lock()
_THUMB_SF_LOCKS: dict[str, threading.Lock] = {}
_THUMB_PRUNE_COUNTER = 0
_REFS_CACHE_LOCK = threading.Lock()
_REFS_CACHE: dict[str, tuple[tuple[int, int, int, int], list[str]]] = {}


def _get_thumb_lock(key: str) -> threading.Lock:
    with _THUMB_SF_LOCK:
        lk = _THUMB_SF_LOCKS.get(key)
        if lk is None:
            if len(_THUMB_SF_LOCKS) > 512:
                # Drop uncontended entries only
                idle_keys = [k for k, v in _THUMB_SF_LOCKS.items() if not v.locked()]
                for k in idle_keys[:256]:
                    _THUMB_SF_LOCKS.pop(k, None)
            lk = threading.Lock()
            _THUMB_SF_LOCKS[key] = lk
        return lk


def _maybe_prune_media_thumbs(thumbs_dir: Path) -> None:
    """Periodic bounded LRU eviction for m_*.jpg, v_*.jpg, and h_*.jpg cache entries."""
    global _THUMB_PRUNE_COUNTER
    _THUMB_PRUNE_COUNTER += 1
    if _THUMB_PRUNE_COUNTER % 16 != 0:
        return
    try:
        entries: list[tuple[float, int, Path]] = []
        total_bytes = 0
        for p in thumbs_dir.iterdir():
            if not p.is_file():
                continue
            nm = p.name
            if not (nm.startswith(("m_", "v_", "h_")) and nm.endswith(".jpg")):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            total_bytes += st.st_size
            entries.append((st.st_mtime, st.st_size, p))
        if len(entries) <= _MAX_MEDIA_THUMB_FILES and total_bytes <= _MAX_MEDIA_THUMB_BYTES:
            return
        entries.sort(key=lambda item: item[0])
        target_files = int(_MAX_MEDIA_THUMB_FILES * 0.75)
        target_bytes = int(_MAX_MEDIA_THUMB_BYTES * 0.75)
        rem_files = len(entries)
        for _mt, sz, p in entries:
            if rem_files <= target_files and total_bytes <= target_bytes:
                break
            try:
                p.unlink(missing_ok=True)
                rem_files -= 1
                total_bytes -= sz
            except OSError:
                pass
    except Exception:
        pass


@functools.lru_cache(maxsize=16)
def _find_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        cand = Path(prefix) / name
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return ""


def classify_file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in HTML_EXTS:
        return "html"
    if ext in ALLOWED_TEXT_EXTENSIONS or path.name.lower().endswith(".example"):
        return "text"
    return "other"


def guess_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _EXTRA_MIMES:
        return _EXTRA_MIMES[ext]
    guessed = mimetypes.guess_type(path.name)[0]
    if guessed:
        return guessed
    if ext in ALLOWED_TEXT_EXTENSIONS:
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def build_content_disposition(filename: str, *, download: bool = False) -> str:
    disposition = "attachment" if download else "inline"
    ascii_fallback = re.sub(r'[^\x20-\x7e]', "_", filename).replace('"', "'").replace("\\", "_")
    if not ascii_fallback.strip("_"):
        ascii_fallback = "file" + Path(filename).suffix
    encoded = urllib.parse.quote(filename, safe="")
    return f"{disposition}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _normalize_ref_path(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("file://"):
        try:
            parsed = urllib.parse.urlparse(s)
            s = urllib.parse.unquote(parsed.path or "")
        except ValueError:
            return ""
    if "#" in s:
        s = s.split("#", 1)[0]
    s = s.rstrip(".,;:!?`])}>\"'")
    return s if s.startswith("/") else ""


def _extract_file_uris_from_text(text: str, out: list[str], seen: set[str]) -> None:
    if not text or "file://" not in text:
        return
    for pattern in (_MD_FILE_LINK_RE, _FILE_URI_RE):
        for m in pattern.finditer(text):
            raw = m.group(1) if pattern is _MD_FILE_LINK_RE else m.group(0)
            clean = _normalize_ref_path(raw)
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)


def extract_conversation_referenced_paths(steps: Iterable[dict[str, Any]]) -> list[str]:
    """Extract explicit local paths referenced inside a conversation's own messages, attachments & tool calls."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = _normalize_ref_path(raw)
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)

    for step in steps or []:
        for mp in step.get("media") or []:
            if isinstance(mp, str):
                _add(mp)
        for att in step.get("attachments") or []:
            if isinstance(att, dict) and isinstance(att.get("path"), str):
                _add(att["path"])
        for tc in step.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            args = tc.get("args") or tc.get("arguments") or {}
            if isinstance(args, dict):
                for key in ("Path", "path", "TargetFile", "AbsolutePath", "file_path"):
                    val = args.get(key)
                    if isinstance(val, str):
                        _add(val)
        content = step.get("content")
        if isinstance(content, str):
            _extract_file_uris_from_text(content, out, seen)
    return out


def extract_transcript_file_references(brain_dir: Path, conversation_id: str) -> list[str]:
    """Scan untruncated transcript logs with (mtime_ns, size) caching to eliminate 403 storms."""
    cid = (conversation_id or "").strip()
    if not cid:
        return []
    logs_dir = brain_dir / cid / ".system_generated" / "logs"
    full_p = logs_dir / "transcript_full.jsonl"
    comp_p = logs_dir / "transcript.jsonl"
    try:
        fst = full_p.stat()
        f_sig = (fst.st_mtime_ns, fst.st_size)
    except OSError:
        f_sig = (0, 0)
    try:
        cst = comp_p.stat()
        c_sig = (cst.st_mtime_ns, cst.st_size)
    except OSError:
        c_sig = (0, 0)
    if f_sig == (0, 0) and c_sig == (0, 0):
        return []

    cache_key = f"{brain_dir}:{cid}"
    sig = (f_sig[0], f_sig[1], c_sig[0], c_sig[1])
    with _REFS_CACHE_LOCK:
        cached = _REFS_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return list(cached[1])

    from app.json_fast import loads_bytes

    source_files = [p for p, s in ((full_p, f_sig), (comp_p, c_sig)) if s != (0, 0)]
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = _normalize_ref_path(raw)
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)

    for target_file in source_files:
        try:
            with target_file.open("rb") as fp:
                for raw_line in fp:
                    if (
                        b"file://" not in raw_line
                        and b'"media"' not in raw_line
                        and b'"attachments"' not in raw_line
                        and b'"tool_calls"' not in raw_line
                    ):
                        continue
                    try:
                        row = loads_bytes(raw_line)
                    except ValueError:
                        _extract_file_uris_from_text(
                            raw_line.decode("utf-8", errors="ignore"), out, seen
                        )
                        continue
                    if not isinstance(row, dict):
                        continue
                    for mp in row.get("media") or ():
                        if isinstance(mp, str):
                            _add(mp)
                        elif isinstance(mp, dict):
                            for k in ("path", "uri", "filePath"):
                                if isinstance(mp.get(k), str):
                                    _add(mp[k])
                    for att in row.get("attachments") or ():
                        if isinstance(att, dict) and isinstance(att.get("path"), str):
                            _add(att["path"])
                    for tc in row.get("tool_calls") or ():
                        if not isinstance(tc, dict):
                            continue
                        args = tc.get("args") or tc.get("arguments") or {}
                        if isinstance(args, dict):
                            for key in ("Path", "path", "TargetFile", "AbsolutePath", "file_path"):
                                val = args.get(key)
                                if isinstance(val, str):
                                    _add(val)
                    content = row.get("content")
                    if isinstance(content, str):
                        _extract_file_uris_from_text(content, out, seen)
        except OSError:
            continue

    with _REFS_CACHE_LOCK:
        if len(_REFS_CACHE) >= 64:
            _REFS_CACHE.clear()
        _REFS_CACHE[cache_key] = (sig, list(out))
    return out


def extract_first_video_path_from_text(text: str) -> str:
    """Extract the first local `file://` video path referenced in an assistant reply."""
    if not text or "file://" not in text:
        return ""
    for m in _FILE_URI_RE.finditer(text):
        raw = m.group(0).rstrip(".,;:!?`])}>\"'")
        try:
            parsed = urllib.parse.urlparse(raw)
            clean = urllib.parse.unquote(parsed.path or "")
        except ValueError:
            continue
        if "#" in clean:
            clean = clean.split("#", 1)[0]
        if clean.startswith("/") and Path(clean).suffix.lower() in VIDEO_EXTS:
            return clean
    return ""


def ensure_video_thumbnail(src_path: Path, thumbs_dir: Path, *, max_dim: int = 640) -> Optional[Path]:
    """Extract and cache a lightweight JPEG poster frame (~25KB) for video thumbnails & player poster."""
    ffmpeg_bin = find_ffmpeg_bin()
    if not ffmpeg_bin:
        return None
    try:
        mtime_ns = src_path.stat().st_mtime_ns
    except OSError:
        return None

    key = hashlib.sha256(f"{src_path}:{mtime_ns}:vt{max_dim}".encode("utf-8")).hexdigest()[:22]
    thumb_file = thumbs_dir / f"v_{key}.jpg"
    if thumb_file.exists() and thumb_file.stat().st_size > 0:
        return thumb_file

    with _get_thumb_lock(f"v_{key}"):
        if thumb_file.exists() and thumb_file.stat().st_size > 0:
            return thumb_file
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        tmp_file = thumbs_dir / f"v_{key}_{secrets.token_hex(4)}.tmp.jpg"
        for seek in ("00:00:00.200", "00:00:00.000"):
            try:
                subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-hide_banner",
                        "-loglevel", "error",
                        "-ss", seek,
                        "-i", str(src_path),
                        "-vframes", "1",
                        "-vf", f"scale='min({max_dim},iw)':-2",
                        "-q:v", "4",
                        str(tmp_file),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
                if tmp_file.exists() and tmp_file.stat().st_size > 0:
                    os.replace(tmp_file, thumb_file)
                    _maybe_prune_media_thumbs(thumbs_dir)
                    return thumb_file
            except Exception:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
    return None


def ensure_image_thumbnail(src_path: Path, thumbs_dir: Path, *, max_dim: int = 640) -> Optional[Path]:
    """Generate and cache a lightweight JPEG thumbnail for fast mobile loading."""
    ext = src_path.suffix.lower()
    if ext == ".svg" or ext == ".gif":
        return None
    try:
        mtime_ns = src_path.stat().st_mtime_ns
    except OSError:
        return None

    key = hashlib.sha256(f"{src_path}:{mtime_ns}:t{max_dim}".encode("utf-8")).hexdigest()[:22]
    thumb_file = thumbs_dir / f"m_{key}.jpg"
    if thumb_file.exists() and thumb_file.stat().st_size > 0:
        return thumb_file

    with _get_thumb_lock(f"m_{key}"):
        if thumb_file.exists() and thumb_file.stat().st_size > 0:
            return thumb_file
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        tmp_file = thumbs_dir / f"m_{key}_{secrets.token_hex(4)}.tmp.jpg"
        try:
            with Image.open(src_path) as img:
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                img.save(tmp_file, format="JPEG", quality=82, optimize=True)
            os.replace(tmp_file, thumb_file)
            _maybe_prune_media_thumbs(thumbs_dir)
            return thumb_file
        except Exception:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass
            if ext in (".heic", ".heif") and Path("/usr/bin/sips").exists():
                try:
                    subprocess.run(
                        [
                            "/usr/bin/sips",
                            "-s", "format", "jpeg",
                            "-s", "formatOptions", "82",
                            "-Z", str(max_dim),
                            str(src_path),
                            "--out", str(tmp_file),
                        ],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                    )
                    if tmp_file.exists() and tmp_file.stat().st_size > 0:
                        os.replace(tmp_file, thumb_file)
                        _maybe_prune_media_thumbs(thumbs_dir)
                        return thumb_file
                except Exception:
                    try:
                        tmp_file.unlink(missing_ok=True)
                    except OSError:
                        pass
    return None


def ensure_heic_jpeg(src_path: Path, thumbs_dir: Path) -> Optional[Path]:
    """Transcode Apple HEIC/HEIF photos to high-quality JPEG via native macOS sips."""
    if src_path.suffix.lower() not in (".heic", ".heif") or not Path("/usr/bin/sips").exists():
        return None
    try:
        mtime_ns = src_path.stat().st_mtime_ns
    except OSError:
        return None

    key = hashlib.sha256(f"{src_path}:{mtime_ns}:heic_full".encode("utf-8")).hexdigest()[:22]
    out_file = thumbs_dir / f"h_{key}.jpg"
    if out_file.exists() and out_file.stat().st_size > 0:
        return out_file

    thumbs_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = thumbs_dir / f"h_{key}_{secrets.token_hex(4)}.tmp.jpg"
    try:
        subprocess.run(
            [
                "/usr/bin/sips",
                "-s", "format", "jpeg",
                "-s", "formatOptions", "90",
                str(src_path),
                "--out", str(tmp_file),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=12,
        )
        if tmp_file.exists() and tmp_file.stat().st_size > 0:
            os.replace(tmp_file, out_file)
            return out_file
    except Exception:
        try:
            tmp_file.unlink(missing_ok=True)
        except OSError:
            pass
    return None


def is_pdf_render_available() -> bool:
    return bool(_find_binary("pdftoppm") and _find_binary("pdfinfo"))


def get_pdf_page_count(pdf_path: Path) -> int:
    pdfinfo_bin = _find_binary("pdfinfo")
    if not pdfinfo_bin:
        return 0
    try:
        mtime_ns = pdf_path.stat().st_mtime_ns
    except OSError:
        return 0

    cache_key = (str(pdf_path), mtime_ns)
    with _PDF_CACHE_LOCK:
        cached = _PDF_PAGE_COUNT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        out = subprocess.check_output(
            [pdfinfo_bin, str(pdf_path)],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=8,
        )
        m = _PDF_PAGES_RE.search(out)
        pages = int(m.group(1)) if m else 0
    except Exception:
        pages = 0

    if pages > 0:
        with _PDF_CACHE_LOCK:
            if len(_PDF_PAGE_COUNT_CACHE) > 256:
                _PDF_PAGE_COUNT_CACHE.clear()
            _PDF_PAGE_COUNT_CACHE[cache_key] = pages
    return pages


def _prune_pdf_cache(pdf_cache_dir: Path) -> None:
    try:
        files = [p for p in pdf_cache_dir.glob("p_*.jpg") if p.is_file()]
        if len(files) <= _MAX_PDF_CACHE_FILES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        remove_count = len(files) - (_MAX_PDF_CACHE_FILES // 2)
        for p in files[:remove_count]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass


def render_pdf_page(
    pdf_path: Path,
    *,
    page: int,
    thumbs_dir: Path,
    dpi: int = 144,
) -> Path:
    """Rasterize a single PDF page on demand via poppler pdftoppm with atomic JPEG caching."""
    pdftoppm_bin = _find_binary("pdftoppm")
    if not pdftoppm_bin:
        raise HTTPException(
            status_code=501,
            detail="Mac 端未安装 pdftoppm，请点击右上角在系统查看器中打开原 PDF",
        )
    if page < 1:
        raise HTTPException(status_code=400, detail="页码必须大于等于 1")

    page_count = get_pdf_page_count(pdf_path)
    if page_count > 0 and page > page_count:
        raise HTTPException(status_code=404, detail=f"页码超出范围（共 {page_count} 页）")

    safe_dpi = max(72, min(220, int(dpi)))
    mtime_ns = pdf_path.stat().st_mtime_ns
    key = hashlib.sha256(
        f"{pdf_path}:{mtime_ns}:p{page}:d{safe_dpi}".encode("utf-8")
    ).hexdigest()[:24]

    pdf_cache_dir = thumbs_dir / "pdf"
    pdf_cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = pdf_cache_dir / f"p_{key}.jpg"
    if cache_file.exists() and cache_file.stat().st_size > 0:
        return cache_file

    tmp_prefix = pdf_cache_dir / f"tmp_{key}_{secrets.token_hex(4)}"
    tmp_jpg = Path(f"{tmp_prefix}.jpg")
    try:
        subprocess.run(
            [
                pdftoppm_bin,
                "-jpeg",
                "-jpegopt", "quality=84",
                "-r", str(safe_dpi),
                "-f", str(page),
                "-l", str(page),
                "-singlefile",
                str(pdf_path),
                str(tmp_prefix),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        if not tmp_jpg.exists() or tmp_jpg.stat().st_size == 0:
            raise HTTPException(status_code=500, detail="PDF 页面渲染失败")
        os.replace(tmp_jpg, cache_file)
        _prune_pdf_cache(pdf_cache_dir)
        return cache_file
    except HTTPException:
        raise
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="PDF 页面渲染超时，请尝试在系统查看器打开")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF 页面渲染失败：{exc}")
    finally:
        try:
            tmp_jpg.unlink(missing_ok=True)
        except OSError:
            pass


def build_file_info(resolved: Path) -> dict[str, Any]:
    kind = classify_file_kind(resolved)
    mime = guess_mime_type(resolved)
    size = resolved.stat().st_size
    info: dict[str, Any] = {
        "path": str(resolved),
        "name": resolved.name,
        "ext": resolved.suffix.lower(),
        "kind": kind,
        "mime_type": mime,
        "size_bytes": size,
        "can_copy_text": kind in ("text", "html"),
    }
    if kind == "pdf":
        render_ok = is_pdf_render_available()
        pages = get_pdf_page_count(resolved) if render_ok else 0
        info["pdf_render_available"] = bool(render_ok and pages > 0)
        info["pdf_page_count"] = pages
    elif kind == "video":
        hls_ok = bool(find_ffmpeg_bin())
        info["video_hls_available"] = hls_ok
        info["video_recommend_smooth"] = bool(
            hls_ok and should_recommend_smooth_video(resolved, size)
        )
    return info


@dataclass(frozen=True)
class PreviewTicket:
    ticket: str
    kind: str  # "html" | "raw"
    entry_path: Path
    root_dir: Path
    filename: str
    created_at: float
    expires_at: float


class PreviewTicketManager:
    """Ephemeral in-memory preview tickets so HTML relative assets & Safari external views
    never expose the long-lived device auth token in browser history or child scripts."""

    TTL_SECONDS = 1800  # 30 minutes
    MAX_TICKETS = 200

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tickets: dict[str, PreviewTicket] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, v in self._tickets.items() if v.expires_at <= now]
        for k in expired:
            self._tickets.pop(k, None)
        if len(self._tickets) > self.MAX_TICKETS:
            ordered = sorted(self._tickets.values(), key=lambda t: t.created_at)
            for item in ordered[: len(self._tickets) - self.MAX_TICKETS]:
                self._tickets.pop(item.ticket, None)

    def issue(self, file_path: Path, *, mode: str = "auto") -> dict[str, Any]:
        kind_raw = classify_file_kind(file_path)
        ticket_kind = "html" if (mode == "html" or (mode == "auto" and kind_raw == "html")) else "raw"
        token = secrets.token_urlsafe(24)
        now = time.time()
        rec = PreviewTicket(
            ticket=token,
            kind=ticket_kind,
            entry_path=file_path.resolve(),
            root_dir=file_path.resolve().parent,
            filename=file_path.name,
            created_at=now,
            expires_at=now + self.TTL_SECONDS,
        )
        with self._lock:
            self._prune_locked(now)
            self._tickets[token] = rec

        encoded_name = urllib.parse.quote(rec.filename, safe="")
        if ticket_kind == "html":
            url = f"/api/preview/html/{token}/{encoded_name}"
        else:
            url = f"/api/preview/raw/{token}/{encoded_name}"
        return {
            "ticket": token,
            "kind": ticket_kind,
            "filename": rec.filename,
            "url": url,
            "expires_in": self.TTL_SECONDS,
        }

    def resolve_html_asset(self, token: str, subpath: str) -> Path:
        now = time.time()
        with self._lock:
            rec = self._tickets.get(token)
            if not rec or rec.expires_at <= now or rec.kind != "html":
                raise HTTPException(status_code=404, detail="预览链接已过期，请返回刷新重试")

        rel = urllib.parse.unquote(subpath or "").lstrip("/")
        if not rel:
            candidate = rec.entry_path
        else:
            candidate = (rec.root_dir / rel).resolve()
            if not _is_within(candidate, rec.root_dir):
                raise HTTPException(status_code=403, detail="禁止越权访问目录外文件")

        # Block hidden VCS/secret dirs & sensitive filenames even inside the same directory
        rel_parts = candidate.relative_to(rec.root_dir).parts if _is_within(candidate, rec.root_dir) else ()
        if any(part in (".git", ".ssh", ".gnupg") for part in rel_parts):
            raise HTTPException(status_code=403, detail="出于安全限制，不允许读取敏感目录")
        if _is_forbidden_secret(candidate):
            raise HTTPException(status_code=403, detail="出于安全限制，不允许读取密钥或私密配置文件")
        if not candidate.exists() or not candidate.is_file():
            raise HTTPException(status_code=404, detail="关联静态资源不存在")
        return candidate

    def issue_hls(self, job_dir: Path, filename: str) -> dict[str, Any]:
        token = secrets.token_urlsafe(24)
        now = time.time()
        resolved_dir = job_dir.resolve()
        rec = PreviewTicket(
            ticket=token,
            kind="hls",
            entry_path=resolved_dir / "index.m3u8",
            root_dir=resolved_dir,
            filename=filename,
            created_at=now,
            expires_at=now + self.TTL_SECONDS,
        )
        with self._lock:
            self._prune_locked(now)
            self._tickets[token] = rec
        return {
            "ticket": token,
            "kind": "hls",
            "filename": filename,
            "url": f"/api/preview/hls/{token}/index.m3u8",
            "expires_in": self.TTL_SECONDS,
        }

    def resolve_hls_asset(self, token: str, asset_name: str) -> Path:
        now = time.time()
        with self._lock:
            rec = self._tickets.get(token)
            if not rec or rec.expires_at <= now or rec.kind != "hls":
                raise HTTPException(status_code=404, detail="视频流会话已过期，请重新打开")
        clean_name = (asset_name or "").strip().lstrip("/")
        if not is_valid_hls_asset_name(clean_name):
            raise HTTPException(status_code=403, detail="非法的视频切片路径")
        candidate = (rec.root_dir / clean_name).resolve()
        if not _is_within(candidate, rec.root_dir):
            raise HTTPException(status_code=403, detail="禁止越权访问目录外文件")
        if not candidate.exists() or not candidate.is_file():
            raise HTTPException(status_code=404, detail="视频切片尚未就绪")
        return candidate

    def resolve_raw_file(self, token: str) -> PreviewTicket:
        now = time.time()
        with self._lock:
            rec = self._tickets.get(token)
            if not rec or rec.expires_at <= now:
                raise HTTPException(status_code=404, detail="预览链接已过期，请返回刷新重试")
        if _is_forbidden_secret(rec.entry_path):
            raise HTTPException(status_code=403, detail="出于安全限制，不允许读取密钥或私密配置文件")
        if not rec.entry_path.exists() or not rec.entry_path.is_file():
            raise HTTPException(status_code=404, detail="文件不存在或已被移动")
        return rec
