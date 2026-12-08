"""Mac-side Apple Silicon hardware-accelerated HLS live-transcoding engine,
smooth 720p MP4 fallback cache, and 2MB capped HTTP 206 Range video streamer."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

SMOOTH_THRESHOLD_BYTES = 12 * 1024 * 1024  # >12 MB defaults to smooth HLS/720p preview
IOS_NON_NATIVE_VIDEO_EXTS = {".mkv", ".webm", ".3gp"}
MAX_VIDEO_CACHE_BYTES = 600 * 1024 * 1024  # 600 MB LRU cap on Mac disk
MAX_VIDEO_CACHE_ITEMS = 12
DEFAULT_OPEN_RANGE_CHUNK = 2 * 1024 * 1024  # 2 MB cap per open-ended Range request

_SINGLE_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_HLS_ASSET_RE = re.compile(r"^(?:index\.m3u8|seg_\d{5}\.ts)$")


@functools.lru_cache(maxsize=1)
def find_ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if Path(cand).exists() and os.access(cand, os.X_OK):
            return cand
    return ""


def should_recommend_smooth_video(path: Path, size_bytes: int) -> bool:
    if path.suffix.lower() in IOS_NON_NATIVE_VIDEO_EXTS:
        return True
    return size_bytes >= SMOOTH_THRESHOLD_BYTES


def is_valid_hls_asset_name(name: str) -> bool:
    return bool(_HLS_ASSET_RE.match(name))


def _dir_size_bytes(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    total += child.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


async def _iter_file_range(
    path: Path, start: int, length: int, chunk_size: int = 262144
) -> AsyncIterator[bytes]:
    """Stream capped byte ranges in 256 KB chunks via os.pread (4x fewer threadpool hops)."""
    fd = await asyncio.to_thread(os.open, str(path), os.O_RDONLY)
    try:
        offset = start
        remaining = length
        while remaining > 0:
            to_read = min(chunk_size, remaining)
            data = await asyncio.to_thread(os.pread, fd, to_read, offset)
            if not data:
                break
            n = len(data)
            offset += n
            remaining -= n
            yield data
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def build_capped_range_response(
    request: Request,
    file_path: Path,
    *,
    media_type: str,
    headers: Optional[dict[str, str]] = None,
    max_open_chunk: int = DEFAULT_OPEN_RANGE_CHUNK,
) -> Response:
    """Serve media with RFC 9110 HTTP 206 Range streaming, capping open-ended `bytes=start-`
    requests to `max_open_chunk` (default 2 MB) so Cloudflare tunnels never stall on 100MB+ replies."""
    file_size = file_path.stat().st_size
    base_headers = dict(headers or {})
    base_headers.setdefault("Accept-Ranges", "bytes")

    range_header = (request.headers.get("range") or "").strip()
    if not range_header or file_size == 0:
        return FileResponse(file_path, media_type=media_type, headers=base_headers)

    m = _SINGLE_RANGE_RE.match(range_header)
    if not m:
        # Delegate multi-range or unusual range headers to Starlette FileResponse
        return FileResponse(file_path, media_type=media_type, headers=base_headers)

    raw_start, raw_end = m.group(1), m.group(2)
    if raw_start == "" and raw_end == "":
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if raw_start == "":
        # Suffix range: last N bytes
        suffix_len = int(raw_end)
        if suffix_len <= 0:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(raw_start)
        if start >= file_size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        if raw_end == "":
            # Cap open-ended range to keep every tunnel response fast & immune to 100MB proxy ceilings
            end = min(file_size - 1, start + max(262_144, max_open_chunk) - 1)
        else:
            end = min(file_size - 1, int(raw_end))
            if end < start:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})

    content_length = end - start + 1
    resp_headers = {
        **base_headers,
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(content_length),
    }

    if request.method.upper() == "HEAD":
        return Response(status_code=206, media_type=media_type, headers=resp_headers)

    return StreamingResponse(
        _iter_file_range(file_path, start, content_length),
        status_code=206,
        media_type=media_type,
        headers=resp_headers,
    )


@dataclass
class _HlsJob:
    job_key: str
    src_path: Path
    job_dir: Path
    state: str = "transcoding"  # "transcoding" | "ready" | "failed"
    error: str = ""
    proc: Optional[subprocess.Popen[bytes]] = None
    done_event: threading.Event = field(default_factory=threading.Event)
    started_at: float = field(default_factory=time.time)


class VideoTranscodeManager:
    """Manages Apple Silicon hardware-accelerated HLS live slicing (2s segments)
    and smooth 720p MP4 fallback with single-flight deduplication and LRU disk cleanup."""

    def __init__(self, thumbs_dir: Path) -> None:
        self.cache_root = thumbs_dir / "video_cache"
        self.ffmpeg_bin = find_ffmpeg_bin()
        self._lock = threading.Lock()
        self._hls_jobs: dict[str, _HlsJob] = {}
        self._mp4_locks: dict[str, threading.Lock] = {}
        self._encoders_checked = False
        self._has_hw_h264 = False
        self._has_hw_aac = False

    def is_available(self) -> bool:
        return bool(self.ffmpeg_bin)

    def _detect_encoders(self) -> tuple[bool, bool]:
        if self._encoders_checked or not self.ffmpeg_bin:
            return self._has_hw_h264, self._has_hw_aac
        with self._lock:
            if self._encoders_checked:
                return self._has_hw_h264, self._has_hw_aac
            try:
                out = subprocess.check_output(
                    [self.ffmpeg_bin, "-hide_banner", "-encoders"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=5,
                )
                self._has_hw_h264 = "h264_videotoolbox" in out
                self._has_hw_aac = "aac_at" in out
            except Exception:
                self._has_hw_h264 = False
                self._has_hw_aac = False
            self._encoders_checked = True
            return self._has_hw_h264, self._has_hw_aac

    def _video_key(self, src_path: Path) -> str:
        st = src_path.stat()
        return hashlib.sha256(
            f"{src_path}:{st.st_mtime_ns}:{st.st_size}:540p24_650k_2s_v3".encode("utf-8")
        ).hexdigest()[:20]

    def _video_filter(self) -> str:
        # 540p (max 960px long edge) @ 24fps keeps total HLS bitrate (~720kbps) safely below
        # mobile Cloudflare Tunnel throughput while staying crisp on iPhone preview sheets.
        return (
            "fps=24,"
            "scale='if(gte(iw,ih),min(960,iw),-2)':'if(gte(iw,ih),-2,min(960,ih))'"
            ":flags=fast_bilinear,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
        )

    def _build_codec_args(self, *, use_hw: bool) -> list[str]:
        has_hw_v, has_hw_a = self._detect_encoders()
        args: list[str] = ["-vf", self._video_filter()]
        if use_hw and has_hw_v:
            args.extend(
                [
                    "-c:v", "h264_videotoolbox",
                    "-b:v", "650k",
                    "-maxrate", "900k",
                    "-bufsize", "1400k",
                    "-profile:v", "main",
                    "-allow_sw", "1",
                    "-g", "48",
                ]
            )
        else:
            args.extend(
                [
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "26",
                    "-maxrate", "900k",
                    "-bufsize", "1400k",
                    "-profile:v", "main",
                    "-g", "48",
                ]
            )
        if use_hw and has_hw_a:
            args.extend(["-c:a", "aac_at", "-b:a", "64k", "-ar", "44100", "-ac", "2"])
        else:
            args.extend(["-c:a", "aac", "-b:a", "64k", "-ar", "44100", "-ac", "2"])
        return args

    @staticmethod
    def _is_hls_complete(job_dir: Path) -> bool:
        m3u8 = job_dir / "index.m3u8"
        if not m3u8.exists():
            return False
        try:
            text = m3u8.read_text(encoding="utf-8", errors="ignore")
            return "#EXT-X-ENDLIST" in text and "seg_00000.ts" in text
        except OSError:
            return False

    @staticmethod
    def _count_ready_segments(job_dir: Path) -> int:
        m3u8 = job_dir / "index.m3u8"
        if not m3u8.exists():
            return 0
        try:
            text = m3u8.read_text(encoding="utf-8", errors="ignore")
            return text.count(".ts")
        except OSError:
            return 0

    def _touch_entry(self, entry: Path) -> None:
        try:
            os.utime(entry, None)
        except OSError:
            pass

    def _prune_cache(self, *, protect_names: Optional[set[str]] = None) -> None:
        if not self.cache_root.exists():
            return
        protected = set(protect_names or set())
        with self._lock:
            for job in self._hls_jobs.values():
                if job.state == "transcoding":
                    protected.add(job.job_dir.name)
        try:
            entries = [e for e in self.cache_root.iterdir() if e.name not in protected]
        except OSError:
            return

        if not entries:
            return

        sized = []
        total_bytes = 0
        for e in entries:
            try:
                mtime = e.stat().st_mtime
            except OSError:
                continue
            sz = _dir_size_bytes(e)
            total_bytes += sz
            sized.append((mtime, sz, e))

        if len(sized) <= MAX_VIDEO_CACHE_ITEMS and total_bytes <= MAX_VIDEO_CACHE_BYTES:
            return

        sized.sort(key=lambda item: item[0])  # oldest first
        for _, sz, e in sized:
            if len(entries) <= MAX_VIDEO_CACHE_ITEMS and total_bytes <= MAX_VIDEO_CACHE_BYTES:
                break
            try:
                if e.is_dir():
                    shutil.rmtree(e, ignore_errors=True)
                else:
                    e.unlink(missing_ok=True)
                total_bytes -= sz
                entries.remove(e)
            except Exception:
                pass

    def _run_hls_worker(self, job: _HlsJob) -> None:
        has_hw_v, _ = self._detect_encoders()
        attempts = [True, False] if has_hw_v else [False]
        last_err = ""

        for use_hw in attempts:
            # Clean any partial files from a failed first attempt before retrying in software mode
            if not use_hw and len(attempts) > 1:
                for p in job.job_dir.glob("*"):
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass

            hw_in = ["-hwaccel", "videotoolbox"] if (use_hw and has_hw_v) else []
            cmd = [
                self.ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                *hw_in,
                "-i", str(job.src_path),
                *self._build_codec_args(use_hw=use_hw),
                "-f", "hls",
                "-hls_time", "2",
                "-hls_list_size", "0",
                "-hls_playlist_type", "event",
                "-hls_flags", "independent_segments+temp_file",
                "-hls_segment_filename", str(job.job_dir / "seg_%05d.ts"),
                str(job.job_dir / "index.m3u8"),
            ]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                with self._lock:
                    job.proc = proc
                _, stderr_bytes = proc.communicate(timeout=1800)
                if proc.returncode == 0 and self._is_hls_complete(job.job_dir):
                    with self._lock:
                        job.state = "ready"
                        job.proc = None
                    self._touch_entry(job.job_dir)
                    job.done_event.set()
                    self._prune_cache(protect_names={job.job_dir.name})
                    return
                last_err = (stderr_bytes or b"").decode("utf-8", errors="ignore").strip()[:240]
            except subprocess.TimeoutExpired:
                try:
                    if job.proc:
                        job.proc.kill()
                except Exception:
                    pass
                last_err = "视频硬件切片超时"
                break
            except Exception as exc:
                last_err = str(exc)[:240]

        with self._lock:
            job.state = "failed"
            job.error = last_err or "视频切片失败"
            job.proc = None
        job.done_event.set()

    def prewarm_hls_background(self, src_path: Path) -> bool:
        """Silently prewarm a single latest-reply large video in background (strict single-flight cap).
        Skips immediately if ffmpeg is missing, file is small, already cached, or another job is active."""
        if not self.ffmpeg_bin or not src_path.is_file():
            return False
        try:
            size = src_path.stat().st_size
        except OSError:
            return False
        if not should_recommend_smooth_video(src_path, size):
            return False

        key = self._video_key(src_path)
        job_dir = self.cache_root / f"hls_{key}"
        if self._is_hls_complete(job_dir):
            self._touch_entry(job_dir)
            return False

        with self._lock:
            # Never spawn concurrent background prewarms so Mac stays cool & quiet
            if any(j.state == "transcoding" for j in self._hls_jobs.values()):
                return False
            existing = self._hls_jobs.get(key)
            if existing and existing.state in ("transcoding", "ready"):
                return False
            job_dir.mkdir(parents=True, exist_ok=True)
            for old in job_dir.glob("*"):
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass
            job = _HlsJob(job_key=key, src_path=src_path, job_dir=job_dir)
            self._hls_jobs[key] = job
            worker = threading.Thread(
                target=self._run_hls_worker,
                args=(job,),
                name=f"agy-prewarm-{key[:8]}",
                daemon=True,
            )
            worker.start()
        return True

    def start_or_get_hls(
        self,
        src_path: Path,
        *,
        wait_first_segment_sec: float = 6.0,
    ) -> dict[str, Any]:
        """Start or reuse an Apple Silicon HLS live-transcoding job and wait until the first
        2-second playable segment lands on disk (typically <0.8s)."""
        if not self.ffmpeg_bin:
            raise HTTPException(
                status_code=501,
                detail="Mac 端未安装 ffmpeg，无法开启流畅边转边播，请切换原画播放",
            )

        key = self._video_key(src_path)
        job_dir = self.cache_root / f"hls_{key}"

        # Fast path: completed disk cache from previous playback
        if self._is_hls_complete(job_dir):
            self._touch_entry(job_dir)
            return {
                "job_key": key,
                "job_dir": job_dir,
                "state": "ready",
                "ready_segments": self._count_ready_segments(job_dir),
            }

        with self._lock:
            existing = self._hls_jobs.get(key)
            if existing and existing.state in ("transcoding", "ready"):
                job = existing
            else:
                job_dir.mkdir(parents=True, exist_ok=True)
                # Clear stale incomplete segments if restarting after a crash or previous failure
                for old in job_dir.glob("*"):
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:
                        pass
                job = _HlsJob(job_key=key, src_path=src_path, job_dir=job_dir)
                self._hls_jobs[key] = job
                worker = threading.Thread(
                    target=self._run_hls_worker,
                    args=(job,),
                    name=f"agy-hls-{key[:8]}",
                    daemon=True,
                )
                worker.start()

        # Wait briefly until at least 2 segments (4s buffer) or full completion land on disk
        # (~0.6s on Apple Silicon) so Safari AVFoundation starts at t=0 without stalling.
        deadline = time.monotonic() + max(0.5, wait_first_segment_sec)
        while time.monotonic() < deadline:
            seg_count = self._count_ready_segments(job.job_dir)
            is_complete = self._is_hls_complete(job.job_dir)
            if seg_count >= 2 or (seg_count >= 1 and is_complete):
                state = "ready" if is_complete else job.state
                return {
                    "job_key": key,
                    "job_dir": job.job_dir,
                    "state": state,
                    "ready_segments": seg_count,
                }
            if job.done_event.is_set():
                break
            time.sleep(0.10)

        if job.state == "failed":
            raise HTTPException(status_code=500, detail=f"流畅模式准备失败：{job.error}")

        seg_count = self._count_ready_segments(job.job_dir)
        if seg_count < 1:
            raise HTTPException(
                status_code=504,
                detail="视频首段切片仍在生成中，请稍候重试或切换原画",
            )
        return {
            "job_key": key,
            "job_dir": job.job_dir,
            "state": "ready" if self._is_hls_complete(job.job_dir) else job.state,
            "ready_segments": seg_count,
        }

    def ensure_smooth_mp4(self, src_path: Path) -> Path:
        """Build or reuse a faststart 720p MP4 for browsers without native HLS (e.g. desktop Chrome).
        Reuses completed HLS segments via instant lossless remux when already cached."""
        if not self.ffmpeg_bin:
            raise HTTPException(
                status_code=501,
                detail="Mac 端未安装 ffmpeg，请切换原画播放",
            )

        key = self._video_key(src_path)
        self.cache_root.mkdir(parents=True, exist_ok=True)
        out_mp4 = self.cache_root / f"mp4_{key}.mp4"
        if out_mp4.exists() and out_mp4.stat().st_size > 0:
            self._touch_entry(out_mp4)
            return out_mp4

        with self._lock:
            lock = self._mp4_locks.setdefault(key, threading.Lock())

        with lock:
            if out_mp4.exists() and out_mp4.stat().st_size > 0:
                self._touch_entry(out_mp4)
                return out_mp4

            tmp_mp4 = self.cache_root / f"tmp_{key}_{secrets.token_hex(4)}.mp4"
            hls_dir = self.cache_root / f"hls_{key}"
            try:
                # Zero-reencode remux if HLS cache already finished for this video
                if self._is_hls_complete(hls_dir):
                    remux = subprocess.run(
                        [
                            self.ffmpeg_bin,
                            "-y",
                            "-hide_banner",
                            "-loglevel", "error",
                            "-i", str(hls_dir / "index.m3u8"),
                            "-c", "copy",
                            "-movflags", "+faststart",
                            str(tmp_mp4),
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=120,
                    )
                    if remux.returncode == 0 and tmp_mp4.exists() and tmp_mp4.stat().st_size > 0:
                        os.replace(tmp_mp4, out_mp4)
                        self._prune_cache(protect_names={out_mp4.name})
                        return out_mp4

                has_hw_v, _ = self._detect_encoders()
                attempts = [True, False] if has_hw_v else [False]
                for use_hw in attempts:
                    hw_in = ["-hwaccel", "videotoolbox"] if (use_hw and has_hw_v) else []
                    res = subprocess.run(
                        [
                            self.ffmpeg_bin,
                            "-y",
                            "-hide_banner",
                            "-loglevel", "error",
                            *hw_in,
                            "-i", str(src_path),
                            *self._build_codec_args(use_hw=use_hw),
                            "-movflags", "+faststart",
                            str(tmp_mp4),
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=600,
                    )
                    if res.returncode == 0 and tmp_mp4.exists() and tmp_mp4.stat().st_size > 0:
                        os.replace(tmp_mp4, out_mp4)
                        self._prune_cache(protect_names={out_mp4.name})
                        return out_mp4
                raise HTTPException(status_code=500, detail="流畅视频生成失败，请切换原画播放")
            finally:
                try:
                    tmp_mp4.unlink(missing_ok=True)
                except OSError:
                    pass

    def shutdown(self) -> None:
        with self._lock:
            jobs = list(self._hls_jobs.values())
        for job in jobs:
            proc = job.proc
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
