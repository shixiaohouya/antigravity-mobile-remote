"""Multi-modal attachment ingestion (images, PDFs, Office docs, text) for mobile uploads."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from app.config import Settings
from app.media_preview import ensure_image_thumbnail, ensure_video_thumbnail

UPLOAD_CHUNK_BYTES = 1024 * 1024  # 1 MB streaming chunks (caps RAM at ~1 MB vs 100 MB spike)

MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB per file (matches Cloudflare tunnel ceiling)

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif", ".bmp",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".html", ".py", ".js", ".ts", ".tsx",
    ".zip", ".tar", ".gz",
    ".mp3", ".wav", ".m4a", ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif", ".avif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp"}

_UNSAFE_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(original_name: str) -> str:
    """Keep readable Chinese/ASCII characters while stripping path traversal and control chars."""
    base = Path(original_name or "attachment.bin").name
    cleaned = _UNSAFE_CHARS_RE.sub("_", base).strip().strip(".")
    if not cleaned:
        cleaned = "attachment.bin"
    if len(cleaned) > 120:
        stem = Path(cleaned).stem[:90]
        suffix = Path(cleaned).suffix[:20]
        cleaned = f"{stem}{suffix}"
    return cleaned


def _generate_thumbnail(src_path: Path, thumb_path: Path) -> bool:
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(src_path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            img.thumbnail((480, 480), Image.Resampling.LANCZOS)
            img.save(thumb_path, format="JPEG", quality=78, optimize=True)
        return True
    except Exception:
        # macOS native sips fallback handles iPhone HEIC/HEIF photos with zero extra pip deps
        if src_path.suffix.lower() in (".heic", ".heif") and Path("/usr/bin/sips").exists():
            try:
                subprocess.run(
                    [
                        "/usr/bin/sips",
                        "-s", "format", "jpeg",
                        "-s", "formatOptions", "78",
                        "-Z", "480",
                        str(src_path),
                        "--out", str(thumb_path),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
                return thumb_path.exists() and thumb_path.stat().st_size > 0
            except Exception:
                return False
        return False


def _generate_video_thumbnail(src_path: Path, thumb_path: Path) -> bool:
    ffmpeg_bin = (
        shutil.which("ffmpeg")
        or ("/opt/homebrew/bin/ffmpeg" if Path("/opt/homebrew/bin/ffmpeg").exists() else "")
        or ("/usr/local/bin/ffmpeg" if Path("/usr/local/bin/ffmpeg").exists() else "")
    )
    if not ffmpeg_bin:
        return False
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    for seek in ("00:00:00.200", "00:00:00.000"):
        try:
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    seek,
                    "-i",
                    str(src_path),
                    "-vframes",
                    "1",
                    "-vf",
                    "scale='min(480,iw)':-2",
                    "-q:v",
                    "5",
                    str(thumb_path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
            )
            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                return True
        except Exception:
            continue
    return False


async def save_uploaded_file(
    upload: UploadFile,
    *,
    settings: Settings,
    project_folder: Optional[str] = None,
    project_id: str = "",
    conversation_id: str = "",
) -> dict[str, Any]:
    """Stream an uploaded file in 1 MB chunks into `<project>/.mobile-inbox/` without blocking
    the event loop on disk writes, Pillow thumbnailing, or ffmpeg poster extraction."""
    safe_name = sanitize_filename(upload.filename or "upload.bin")
    ext = Path(safe_name).suffix.lower()
    if ext and ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext}")

    att_id = uuid.uuid4().hex[:16]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    batch_folder = f"{stamp}_{att_id[:6]}"

    if project_folder and Path(project_folder).exists() and Path(project_folder).is_dir():
        target_dir = Path(project_folder) / ".mobile-inbox" / batch_folder
    else:
        target_dir = settings.fallback_inbox_dir / batch_folder

    await asyncio.to_thread(target_dir.mkdir, parents=True, exist_ok=True)
    stored_path = target_dir / safe_name
    tmp_path = target_dir / f".{safe_name}.{att_id[:6]}.part"

    size = 0
    fp = await asyncio.to_thread(tmp_path.open, "wb")
    try:
        while True:
            chunk = await upload.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_FILE_SIZE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"文件 {safe_name} 超过 100MB 限制（当前 >{MAX_FILE_SIZE_BYTES // 1024 // 1024}MB）",
                )
            await asyncio.to_thread(fp.write, chunk)
        await asyncio.to_thread(fp.close)
        if size == 0:
            raise HTTPException(status_code=400, detail=f"文件 {safe_name} 为空")
        await asyncio.to_thread(os.replace, tmp_path, stored_path)
    except BaseException:
        try:
            fp.close()
        except Exception:
            pass
        try:
            tmp_path.unlink(missing_ok=True)
            if not any(target_dir.iterdir()):
                target_dir.rmdir()
        except OSError:
            pass
        raise

    mime_type = (
        upload.content_type
        or mimetypes.guess_type(safe_name)[0]
        or "application/octet-stream"
    )

    thumb_path_str = ""
    if ext in IMAGE_EXTENSIONS or mime_type.startswith("image/"):
        thumb_file = await asyncio.to_thread(
            ensure_image_thumbnail, stored_path, settings.thumbs_dir, max_dim=480
        )
        if thumb_file is None:
            fallback_thumb = settings.thumbs_dir / f"{att_id}.jpg"
            if await asyncio.to_thread(_generate_thumbnail, stored_path, fallback_thumb):
                thumb_file = fallback_thumb
        if thumb_file is not None:
            thumb_path_str = str(thumb_file)
    elif ext in VIDEO_EXTENSIONS or mime_type.startswith("video/"):
        thumb_file = await asyncio.to_thread(
            ensure_video_thumbnail, stored_path, settings.thumbs_dir, max_dim=480
        )
        if thumb_file is not None:
            thumb_path_str = str(thumb_file)

    return {
        "id": att_id,
        "conversation_id": conversation_id,
        "project_id": project_id,
        "filename": safe_name,
        "stored_path": str(stored_path),
        "thumb_path": thumb_path_str,
        "mime_type": mime_type,
        "size_bytes": size,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def register_existing_attachment(
    resolved_path: Path,
    *,
    settings: Settings,
    project_id: str = "",
    conversation_id: str = "",
) -> dict[str, Any]:
    """Zero-copy registration of an already-authorized local file, reusing content-hashed thumbs."""
    if not resolved_path.exists() or not resolved_path.is_file():
        raise HTTPException(status_code=404, detail="原附件文件不存在或已被移除")
    size = resolved_path.stat().st_size
    safe_name = sanitize_filename(resolved_path.name)
    ext = resolved_path.suffix.lower()
    mime_type = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    att_id = uuid.uuid4().hex[:16]

    thumb_path_str = ""
    if ext in IMAGE_EXTENSIONS or mime_type.startswith("image/"):
        thumb_file = ensure_image_thumbnail(resolved_path, settings.thumbs_dir, max_dim=480)
        if thumb_file is not None:
            thumb_path_str = str(thumb_file)
    elif ext in VIDEO_EXTENSIONS or mime_type.startswith("video/"):
        thumb_file = ensure_video_thumbnail(resolved_path, settings.thumbs_dir, max_dim=480)
        if thumb_file is not None:
            thumb_path_str = str(thumb_file)

    return {
        "id": att_id,
        "conversation_id": conversation_id,
        "project_id": project_id,
        "filename": safe_name,
        "stored_path": str(resolved_path),
        "thumb_path": thumb_path_str,
        "mime_type": mime_type,
        "size_bytes": size,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def build_prompt_with_attachments(
    user_text: str,
    attachments: list[dict[str, Any]],
) -> str:
    """Assemble prompt text instructing Antigravity to inspect uploaded attachments via read_file."""
    clean_text = (user_text or "").strip()
    if not attachments:
        return clean_text

    lines = [
        f"[手机端附件投喂：共 {len(attachments)} 个文件，请先调用 read_file 查看以下本地绝对路径中的文件内容]"
    ]
    for idx, att in enumerate(attachments, start=1):
        lines.append(
            f"{idx}. {att['filename']} ({att.get('mime_type', 'file')}): {att['stored_path']}"
        )
    header = "\n".join(lines)
    if clean_text:
        return f"{header}\n\n{clean_text}"
    return f"{header}\n\n请先查看上述附件并简要说明你看到的核心内容，等待我下一步指令。"
