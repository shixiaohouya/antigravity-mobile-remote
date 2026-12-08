#!/usr/bin/env python3
"""Automated, privacy-audited release packager for Antigravity Mobile Remote.

Builds a standalone, ready-to-run UTF-8 ZIP archive (including pre-compiled web/dist
so recipients don't need Node.js/pnpm) without touching live local secrets or data.

Usage:
    python3 scripts/build_release.py --version 1.0.0
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERIC_SECRET_PATTERNS = [
    r'CLOUDFLARE_TUNNEL_TOKEN="[^"]+[A-Za-z0-9]{20,}',
    r"BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY",
    r"\bgh[po]_[A-Za-z0-9]{20,}\b",
    r"/Volumes/[^/\s\"']+/Antigravity-App",
]


def load_forbidden_regex() -> re.Pattern[str]:
    patterns = list(GENERIC_SECRET_PATTERNS)
    local_list = ROOT / ".privacy-blocklist.txt"
    if local_list.exists():
        for line in local_list.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#"):
                patterns.append(clean)
    return re.compile("|".join(patterns), re.IGNORECASE)


class UTF8ZipInfo(zipfile.ZipInfo):
    """Force UTF-8 filename flag (0x800) on every ZIP entry for macOS/Windows fidelity."""

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:
        self.flag_bits |= 0x800
        return self.filename.encode("utf-8"), self.flag_bits


def ignore_junk(_dirpath: str, names: list[str]) -> list[str]:
    bad = {"__pycache__", ".pytest_cache", ".DS_Store", "node_modules", ".venv", "tsconfig.tsbuildinfo"}
    return [n for n in names if n in bad or n.endswith((".pyc", ".pyo"))]


def build_release(version: str, skip_build: bool = False) -> Path:
    version_clean = version.lstrip("v")
    release_dir = ROOT / "release"
    stage_base = release_dir / "_staging"
    stage = stage_base / "Antigravity-Mobile-Remote"
    out_zip = release_dir / f"Antigravity-Mobile-Remote-v{version_clean}.zip"

    if not skip_build:
        print("[1/5] Building latest frontend PWA (pnpm build)...")
        subprocess.run(["pnpm", "build"], cwd=ROOT / "web", check=True)
    else:
        print("[1/5] Reusing existing web/dist/ (--skip-build)...")

    if not (ROOT / "web" / "dist" / "index.html").exists():
        raise RuntimeError("web/dist/index.html missing — run without --skip-build")

    print("[2/5] Copying clean files into staging...")
    if stage_base.exists():
        shutil.rmtree(stage_base)
    stage.mkdir(parents=True)

    # Top-level files
    for fname in (
        "README.md",
        "README_EN.md",
        "LICENSE",
        "CHANGELOG.md",
        "install.sh",
        "start_mobile_bridge.sh",
    ):
        src = ROOT / fname
        if src.exists():
            shutil.copy2(src, stage / fname)

    # Server (code + tests + requirements + example template ONLY)
    shutil.copytree(ROOT / "server" / "app", stage / "server" / "app", ignore=ignore_junk)
    shutil.copytree(ROOT / "server" / "tests", stage / "server" / "tests", ignore=ignore_junk)
    shutil.copy2(ROOT / "server" / "run.py", stage / "server" / "run.py")
    shutil.copy2(ROOT / "server" / "requirements.txt", stage / "server" / "requirements.txt")
    (stage / "server" / "data").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        ROOT / "server" / "data" / "tunnel.env.example",
        stage / "server" / "data" / "tunnel.env.example",
    )

    # Web (source + public + build scripts + pre-built dist)
    shutil.copytree(ROOT / "web" / "src", stage / "web" / "src", ignore=ignore_junk)
    shutil.copytree(ROOT / "web" / "public", stage / "web" / "public", ignore=ignore_junk)
    if (ROOT / "web" / "scripts").exists():
        shutil.copytree(ROOT / "web" / "scripts", stage / "web" / "scripts", ignore=ignore_junk)
    shutil.copytree(ROOT / "web" / "dist", stage / "web" / "dist", ignore=ignore_junk)
    for fname in ("package.json", "pnpm-lock.yaml", "tsconfig.json", "vite.config.ts", "index.html"):
        shutil.copy2(ROOT / "web" / fname, stage / "web" / fname)

    # Plugin (clean files + template files rendered to clean defaults; NEVER copy machine-local sidecar/hooks/SKILL)
    (stage / "plugin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "plugin" / "plugin.json", stage / "plugin" / "plugin.json")
    shutil.copy2(ROOT / "plugin" / "README.md", stage / "plugin" / "README.md")
    shutil.copytree(ROOT / "plugin" / "assets", stage / "plugin" / "assets", ignore=ignore_junk)
    shutil.copytree(ROOT / "plugin" / "hooks", stage / "plugin" / "hooks", ignore=ignore_junk)
    (stage / "plugin" / "sidecars" / "mobile-bridge").mkdir(parents=True, exist_ok=True)
    (stage / "plugin" / "skills" / "mobile-remote").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "plugin" / "hooks.json.example", stage / "plugin" / "hooks.json")
    shutil.copy2(ROOT / "plugin" / "hooks.json.example", stage / "plugin" / "hooks.json.example")
    shutil.copy2(
        ROOT / "plugin" / "sidecars" / "mobile-bridge" / "sidecar.json.example",
        stage / "plugin" / "sidecars" / "mobile-bridge" / "sidecar.json",
    )
    shutil.copy2(
        ROOT / "plugin" / "sidecars" / "mobile-bridge" / "sidecar.json.example",
        stage / "plugin" / "sidecars" / "mobile-bridge" / "sidecar.json.example",
    )
    shutil.copy2(
        ROOT / "plugin" / "skills" / "mobile-remote" / "SKILL.md.example",
        stage / "plugin" / "skills" / "mobile-remote" / "SKILL.md",
    )
    shutil.copy2(
        ROOT / "plugin" / "skills" / "mobile-remote" / "SKILL.md.example",
        stage / "plugin" / "skills" / "mobile-remote" / "SKILL.md.example",
    )

    # Docs (only public docs, never private ops guide)
    (stage / "docs").mkdir(parents=True, exist_ok=True)
    for fname in ("永久固定域名配置指南.md", "permanent-domain-guide.md"):
        src = ROOT / "docs" / fname
        if src.exists():
            shutil.copy2(src, stage / "docs" / fname)

    # Design reference
    if (ROOT / ".stitch" / "DESIGN.md").exists():
        (stage / ".stitch").mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / ".stitch" / "DESIGN.md", stage / ".stitch" / "DESIGN.md")

    # Preserve executable bits
    for rel in (
        "install.sh",
        "start_mobile_bridge.sh",
        "server/run.py",
        "plugin/hooks/notify_activity.py",
        "plugin/hooks/notify_stop.py",
        "plugin/hooks/remote_approval.py",
    ):
        target = stage / rel
        if target.exists():
            target.chmod(0o755)

    print("[3/5] Running privacy & leak scan across all staged text files...")
    forbidden_re = load_forbidden_regex()
    leaks: list[str] = []
    for p in stage.rglob("*"):
        if not p.is_file() or p.suffix.lower() in (
            ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff2", ".br", ".gz"
        ):
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        m = forbidden_re.search(text)
        if m:
            leaks.append(f"{p.relative_to(stage)}: matched {m.group(0)!r}")
    if leaks:
        raise RuntimeError("Privacy leak detected in release staging:\n" + "\n".join(leaks))

    print(f"[4/5] Packing UTF-8 ZIP -> {out_zip} ...")
    if out_zip.exists():
        out_zip.unlink()
    entries = [p for p in sorted(stage.rglob("*")) if p.is_file()]
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in entries:
            arcname = p.relative_to(stage_base).as_posix()
            st = p.stat()
            base_zi = zipfile.ZipInfo.from_file(p, arcname)
            zi = UTF8ZipInfo(filename=arcname, date_time=base_zi.date_time)
            zi.create_system = 3
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.flag_bits |= 0x800
            zi.external_attr = (stat.S_IMODE(st.st_mode) | stat.S_IFREG) << 16
            zf.writestr(zi, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    print("[5/5] Verifying ZIP integrity, UTF-8 flags, and permissions...")
    with zipfile.ZipFile(out_zip, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"Corrupt ZIP entry: {bad}")
        for info in zf.infolist():
            assert info.flag_bits & 0x800, f"Missing UTF-8 flag: {info.filename}"
        by_name = {i.filename: i for i in zf.infolist()}
        for script in ("Antigravity-Mobile-Remote/install.sh", "Antigravity-Mobile-Remote/start_mobile_bridge.sh"):
            mode = (by_name[script].external_attr >> 16) & 0o777
            assert mode & 0o111, f"Missing +x on {script}"

    shutil.rmtree(stage_base)
    size_kb = out_zip.stat().st_size / 1024
    print(f"OK: {out_zip} ({len(entries)} files, {size_kb:.1f} KB)")
    return out_zip


def main() -> None:
    parser = argparse.ArgumentParser(description="Build privacy-audited release ZIP")
    parser.add_argument("--version", default="1.0.0", help="SemVer version (e.g. 1.0.0)")
    parser.add_argument("--skip-build", action="store_true", help="Reuse existing web/dist")
    args = parser.parse_args()
    build_release(args.version, skip_build=args.skip_build)


if __name__ == "__main__":
    main()
