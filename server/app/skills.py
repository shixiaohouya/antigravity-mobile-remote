"""Antigravity Skill discovery (workspace, user global, enabled plugins, and builtins)."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app.config import Settings

INTERNAL_ONLY_SKILLS = {"swarm_monitor", "swarm_pane"}

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---(?:\s*\n|\Z)", re.DOTALL)


def _strip_yaml_quotes(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def parse_skill_frontmatter(skill_md: Path) -> dict[str, Any]:
    """Parse name/description/disable-model-invocation from SKILL.md YAML frontmatter (reads <=8KB)."""
    try:
        with skill_md.open("r", encoding="utf-8", errors="ignore") as fh:
            raw = fh.read(8192)
    except Exception:
        return {}

    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return {}

    block = m.group(1)
    result: dict[str, Any] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" in line and not line[0].isspace():
            key, rest = line.split(":", 1)
            key = key.strip()
            val = rest.strip()
            if val in (">", "|", ">-", "|-"):
                buf: list[str] = []
                i += 1
                while i < len(lines) and (lines[i].startswith(" ") or lines[i].startswith("\t") or not lines[i].strip()):
                    buf.append(lines[i].strip())
                    i += 1
                result[key] = " ".join(x for x in buf if x).strip()
                continue
            else:
                result[key] = _strip_yaml_quotes(val)
        i += 1
    return result


class SkillRegistry:
    """Discovers Antigravity skills across workspace, user config, plugins, and builtins."""

    CACHE_TTL_SEC = 15.0

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._global_cache: Optional[tuple[float, list[dict[str, Any]]]] = None

    def _get_global_skills(self, *, now: float, force_refresh: bool) -> list[dict[str, Any]]:
        if not force_refresh:
            with self._lock:
                gcache = self._global_cache
            if gcache is not None:
                gts, gitems = gcache
                if (now - gts) < 60.0:
                    return gitems
        disabled_plugins = self._disabled_plugins()
        collected: list[dict[str, Any]] = []
        collected.extend(
            self._scan_dir(
                self.settings.antigravity_config_dir / "skills",
                scope="user",
                scope_label="个人技能",
            )
        )
        plugins_root = self.settings.antigravity_config_dir / "plugins"
        if plugins_root.is_dir():
            for plug in sorted(plugins_root.iterdir(), key=lambda p: p.name.lower()):
                if not plug.is_dir() or plug.name.startswith("."):
                    continue
                if plug.name in disabled_plugins:
                    continue
                collected.extend(
                    self._scan_dir(
                        plug / "skills",
                        scope="plugin",
                        scope_label="插件技能",
                        plugin_name=plug.name,
                    )
                )
        collected.extend(
            self._scan_dir(
                self.settings.antigravity_app_data_dir / "builtin" / "skills",
                scope="builtin",
                scope_label="系统内置",
            )
        )
        with self._lock:
            self._global_cache = (now, collected)
        return collected

    def _disabled_plugins(self) -> set[str]:
        cfg_file = self.settings.antigravity_config_dir / "config.json"
        if not cfg_file.exists():
            return set()
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            plugins_cfg = data.get("plugins") or {}
            disabled: set[str] = set()
            if isinstance(plugins_cfg, dict):
                for name, meta in plugins_cfg.items():
                    if isinstance(meta, dict) and meta.get("enabled") is False:
                        disabled.add(str(name))
            return disabled
        except Exception:
            return set()

    def _workspace_excluded_skills(self, project_folder: Optional[Path]) -> set[str]:
        if not project_folder:
            return set()
        skills_json = project_folder / ".agents" / "skills.json"
        if not skills_json.exists():
            return set()
        try:
            data = json.loads(skills_json.read_text(encoding="utf-8"))
            excl = data.get("exclude") or []
            if isinstance(excl, list):
                return {str(x).strip() for x in excl if str(x).strip()}
        except Exception:
            pass
        return set()

    def _scan_dir(
        self,
        base_dir: Path,
        *,
        scope: str,
        scope_label: str,
        plugin_name: str = "",
    ) -> list[dict[str, Any]]:
        if not base_dir.exists() or not base_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        try:
            children = sorted(base_dir.iterdir(), key=lambda p: p.name.lower())
        except Exception:
            return []
        for child in children:
            if child.name.startswith("."):
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            meta = parse_skill_frontmatter(skill_md)
            name = str(meta.get("name") or child.name).strip()
            if not name or name in INTERNAL_ONLY_SKILLS:
                continue
            desc = str(meta.get("description") or "").strip()
            items.append(
                {
                    "name": name,
                    "description": desc[:260],
                    "scope": scope,
                    "scope_label": scope_label,
                    "plugin_name": plugin_name,
                    "slash_command": f"/{name}",
                    "manual_only": str(meta.get("disable-model-invocation", "")).lower() == "true",
                }
            )
        return items

    def list_skills(
        self,
        *,
        project_folder: Optional[str] = None,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        cache_key = (project_folder or "").strip()
        now = time.time()
        if not force_refresh:
            with self._lock:
                entry = self._cache.get(cache_key)
            if entry is not None:
                ts, cached = entry
                if now - ts < self.CACHE_TTL_SEC:
                    return cached

        proj_path = Path(cache_key).expanduser() if cache_key else None
        if proj_path and not proj_path.is_dir():
            proj_path = None

        excluded = self._workspace_excluded_skills(proj_path)

        collected: list[dict[str, Any]] = []

        # 1. Project workspace skills & workspace plugins (highest priority)
        if proj_path:
            collected.extend(
                self._scan_dir(
                    proj_path / ".agents" / "skills",
                    scope="workspace",
                    scope_label="当前项目",
                )
            )
            ws_plugins = proj_path / ".agents" / "plugins"
            if ws_plugins.is_dir():
                for plug in sorted(ws_plugins.iterdir(), key=lambda p: p.name.lower()):
                    if plug.is_dir() and not plug.name.startswith("."):
                        collected.extend(
                            self._scan_dir(
                                plug / "skills",
                                scope="workspace",
                                scope_label="项目插件",
                                plugin_name=plug.name,
                            )
                        )

        # 2-4. Shared cached user/plugin/builtin skills (never rescanned per project)
        collected.extend(self._get_global_skills(now=now, force_refresh=force_refresh))

        # Deduplicate preserving priority order and applying workspace exclusions
        deduped: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in collected:
            nm = item["name"]
            if nm in seen:
                continue
            if item["scope"] != "workspace" and nm in excluded:
                continue
            seen.add(nm)
            deduped.append(item)

        with self._lock:
            self._cache[cache_key] = (now, deduped)
        return deduped
