"""SQLite incremental index over Antigravity desktop conversations and projects."""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.indexer.transcript_parser import (
    compute_context_metrics,
    extract_live_activity,
    extract_modified_files,
    hydrate_full_rows,
    normalize_step,
    read_jsonl,
    summarize_conversation_from_rows,
)


def _decode_folder_uri(uri: str) -> str:
    if uri.startswith("file://"):
        parsed = urllib.parse.urlparse(uri)
        if parsed.path:
            return urllib.parse.unquote(parsed.path)
        return urllib.parse.unquote(uri[7:])
    return uri


def _extract_resource_folders(resources: Any) -> list[str]:
    """Extract folder paths from Antigravity projectResources (both legacy top-level folderUri
    and nested gitFolder / localFolder / workspaceFolder objects)."""
    folders: list[str] = []
    seen: set[str] = set()

    def _visit(obj: Any) -> None:
        if isinstance(obj, dict):
            uri = obj.get("folderUri")
            if isinstance(uri, str) and uri.strip():
                decoded = _decode_folder_uri(uri.strip())
                if decoded and decoded not in seen:
                    seen.add(decoded)
                    folders.append(decoded)
            for k, v in obj.items():
                if k != "folderUri" and isinstance(v, (dict, list)):
                    _visit(v)
        elif isinstance(obj, list):
            for item in obj:
                _visit(item)

    _visit(resources)
    return folders


def extract_parent_conversation_id(item: dict[str, Any]) -> str:
    """Identify child/subagent/workflow conversations via parentConversationId
    OR rootConversationId != conversation id (used by run_workflow child agents)."""
    cid = str(item.get("id") or "").strip()
    meta = item.get("metadata") or {}
    parent_id = str(meta.get("parentConversationId") or "").strip()
    if parent_id:
        return parent_id
    root_id = str(meta.get("rootConversationId") or "").strip()
    if root_id and cid and root_id != cid:
        return root_id
    return ""


class ConversationIndexStore:
    """Thread-safe WAL SQLite store that incrementally indexes ~/.gemini/antigravity/brain."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path = settings.db_path
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    primary_folder TEXT DEFAULT '',
                    folders_json TEXT DEFAULT '[]',
                    updated_at REAL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    project_id TEXT DEFAULT '',
                    project_name TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    run_state TEXT DEFAULT 'RUN_STATE_IDLE',
                    model TEXT DEFAULT '',
                    created_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    step_count INTEGER DEFAULT 0,
                    transcript_path TEXT DEFAULT '',
                    transcript_mtime_ns INTEGER DEFAULT 0,
                    transcript_size INTEGER DEFAULT 0,
                    context_json TEXT DEFAULT '{}',
                    modified_files_json TEXT DEFAULT '[]',
                    pinned INTEGER DEFAULT 0,
                    starred INTEGER DEFAULT 0,
                    archived INTEGER DEFAULT 0,
                    tags_json TEXT DEFAULT '[]',
                    parent_conversation_id TEXT DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_conv_updated
                    ON conversations(archived, pinned DESC, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_conv_project
                    ON conversations(project_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT DEFAULT '',
                    project_id TEXT DEFAULT '',
                    filename TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    thumb_path TEXT DEFAULT '',
                    mime_type TEXT DEFAULT 'application/octet-stream',
                    size_bytes INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def sync_projects(self) -> dict[str, dict[str, Any]]:
        """Read ~/.gemini/config/projects/*.json and upsert into SQLite."""
        projects_dir = self.settings.projects_dir
        projects_map: dict[str, dict[str, Any]] = {}
        if not projects_dir.exists():
            return projects_map

        rows_to_upsert: list[tuple[Any, ...]] = []
        for path in projects_dir.glob("*.json"):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            pid = str(raw.get("id") or path.stem)
            name = str(raw.get("name") or pid)
            resources = (raw.get("projectResources") or {}).get("resources") or []
            folders = _extract_resource_folders(resources)
            primary = folders[0] if folders else ""
            mtime = path.stat().st_mtime
            item = {
                "id": pid,
                "name": name,
                "primary_folder": primary,
                "folders": folders,
                "updated_at": mtime,
            }
            projects_map[pid] = item
            rows_to_upsert.append(
                (pid, name, primary, json.dumps(folders, ensure_ascii=False), mtime)
            )

        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO projects (id, name, primary_folder, folders_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    primary_folder=excluded.primary_folder,
                    folders_json=excluded.folders_json,
                    updated_at=excluded.updated_at
                """,
                rows_to_upsert,
            )
        return projects_map

    def merge_live_conversations(
        self,
        live_items: list[dict[str, Any]],
        projects_map: Optional[dict[str, dict[str, Any]]] = None,
    ) -> int:
        """Merge authoritative metadata (title, projectId, runState, annotations) from ConversationService."""
        if not live_items:
            return 0
        if projects_map is None:
            projects_map = {p["id"]: p for p in self.list_projects()}

        updated = 0
        with self._lock, self._connect() as conn:
            for item in live_items:
                cid = str(item.get("id", "")).strip()
                if not cid:
                    continue
                meta = item.get("metadata") or {}
                ann = item.get("annotations") or {}
                state = item.get("state") or {}

                project_id = str(meta.get("projectId") or "")
                project_name = (
                    projects_map[project_id]["name"]
                    if project_id in projects_map
                    else ""
                )
                title = str(ann.get("title") or state.get("summary") or "").strip()
                summary = str(state.get("summary") or "").strip()
                run_state = str(state.get("runState") or "RUN_STATE_IDLE")
                created_at = str(meta.get("createTime") or "")
                updated_at = str(state.get("updateTime") or created_at)
                pinned = 1 if ann.get("pinned") else 0
                starred = 1 if ann.get("starred") else 0
                archived = 1 if ann.get("archived") else 0
                tags = ann.get("tags") or meta.get("tags") or []
                parent_id = extract_parent_conversation_id(item)

                transcript_path = (
                    self.settings.brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
                )
                t_path_str = str(transcript_path) if transcript_path.exists() else ""

                conn.execute(
                    """
                    INSERT INTO conversations (
                        id, project_id, project_name, title, summary, run_state,
                        created_at, updated_at, transcript_path,
                        pinned, starred, archived, tags_json, parent_conversation_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        project_id = CASE WHEN excluded.project_id != '' THEN excluded.project_id ELSE conversations.project_id END,
                        project_name = CASE WHEN excluded.project_name != '' THEN excluded.project_name ELSE conversations.project_name END,
                        title = CASE WHEN excluded.title != '' THEN excluded.title ELSE conversations.title END,
                        summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE conversations.summary END,
                        run_state = excluded.run_state,
                        created_at = CASE WHEN excluded.created_at != '' THEN excluded.created_at ELSE conversations.created_at END,
                        updated_at = CASE WHEN excluded.updated_at > conversations.updated_at THEN excluded.updated_at ELSE conversations.updated_at END,
                        transcript_path = CASE WHEN excluded.transcript_path != '' THEN excluded.transcript_path ELSE conversations.transcript_path END,
                        pinned = excluded.pinned,
                        starred = excluded.starred,
                        archived = excluded.archived,
                        tags_json = excluded.tags_json,
                        parent_conversation_id = CASE WHEN excluded.parent_conversation_id != '' THEN excluded.parent_conversation_id ELSE conversations.parent_conversation_id END
                    """,
                    (
                        cid,
                        project_id,
                        project_name,
                        title,
                        summary,
                        run_state,
                        created_at,
                        updated_at,
                        t_path_str,
                        pinned,
                        starred,
                        archived,
                        json.dumps(tags, ensure_ascii=False),
                        parent_id,
                    ),
                )
                updated += 1
        return updated

    def prune_non_live_conversations(self, authoritative_live_ids: set[str]) -> list[str]:
        """Remove stale subagent/orphan/deleted rows not present in full desktop ListConversations.
        Returns the list of removed conversation IDs."""
        if not authoritative_live_ids:
            return []
        with self._lock, self._connect() as conn:
            existing_ids = [
                str(row["id"]) for row in conn.execute("SELECT id FROM conversations").fetchall()
            ]
            stale_ids = [cid for cid in existing_ids if cid not in authoritative_live_ids]
            if not stale_ids:
                return []
            # Delete in chunks well below SQLite's parameter limit
            chunk_size = 400
            for i in range(0, len(stale_ids), chunk_size):
                chunk = stale_ids[i : i + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"DELETE FROM conversations WHERE id IN ({placeholders})",
                    chunk,
                )
            return stale_ids

    def sync_transcripts(
        self,
        only_conversation_id: Optional[str] = None,
        *,
        only_existing: bool = False,
    ) -> dict[str, int]:
        """Incrementally parse modified transcript.jsonl files into SQLite.

        When `only_existing=True` (normal online mode backed by desktop ListConversations),
        only updates already-indexed top-level conversations so historical subagent/workflow
        directories under `brain/` are never re-inserted as bogus main conversations.
        """
        brain_dir = self.settings.brain_dir
        if not brain_dir.exists():
            return {"scanned": 0, "parsed": 0}

        with self._lock, self._connect() as conn:
            existing: dict[str, tuple[int, int, str, str]] = {
                row["id"]: (
                    int(row["transcript_mtime_ns"] or 0),
                    int(row["transcript_size"] or 0),
                    str(row["title"] or ""),
                    str(row["parent_conversation_id"] or ""),
                )
                for row in conn.execute(
                    "SELECT id, transcript_mtime_ns, transcript_size, title, parent_conversation_id FROM conversations"
                )
            }

            if only_conversation_id:
                cand = (
                    brain_dir
                    / only_conversation_id
                    / ".system_generated"
                    / "logs"
                    / "transcript.jsonl"
                )
                candidates = [cand] if cand.exists() else []
            elif only_existing:
                candidates = []
                for cid, meta_tuple in existing.items():
                    if meta_tuple[3]:  # skip known child/subagent rows
                        continue
                    cand = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
                    if cand.exists():
                        candidates.append(cand)
            else:
                candidates = list(brain_dir.glob("*/.system_generated/logs/transcript.jsonl"))

            parsed = 0
            for t_path in candidates:
                cid = t_path.parent.parent.parent.name
                prev = existing.get(cid)
                if only_existing and prev is None:
                    continue
                if prev and prev[3]:
                    continue
                try:
                    st = t_path.stat()
                except OSError:
                    continue
                mtime_ns = st.st_mtime_ns
                size = st.st_size
                if prev and prev[0] == mtime_ns and prev[1] == size:
                    continue

                rows = read_jsonl(t_path)
                if not rows:
                    continue

                ctx = compute_context_metrics(rows)
                mod_files = extract_modified_files(rows)
                fallback_title, fallback_summary, created_at, updated_at = (
                    summarize_conversation_from_rows(rows)
                )

                conn.execute(
                    """
                    INSERT INTO conversations (
                        id, title, summary, model, created_at, updated_at,
                        step_count, transcript_path, transcript_mtime_ns, transcript_size,
                        context_json, modified_files_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = CASE WHEN conversations.title != '' THEN conversations.title ELSE excluded.title END,
                        summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE conversations.summary END,
                        model = CASE WHEN excluded.model != '' THEN excluded.model ELSE conversations.model END,
                        created_at = CASE WHEN conversations.created_at != '' THEN conversations.created_at ELSE excluded.created_at END,
                        updated_at = CASE WHEN excluded.updated_at > conversations.updated_at THEN excluded.updated_at ELSE conversations.updated_at END,
                        step_count = excluded.step_count,
                        transcript_path = excluded.transcript_path,
                        transcript_mtime_ns = excluded.transcript_mtime_ns,
                        transcript_size = excluded.transcript_size,
                        context_json = excluded.context_json,
                        modified_files_json = excluded.modified_files_json
                    """,
                    (
                        cid,
                        fallback_title,
                        fallback_summary,
                        str(ctx.get("model") or ""),
                        created_at,
                        updated_at,
                        len(rows),
                        str(t_path),
                        mtime_ns,
                        size,
                        json.dumps(ctx, ensure_ascii=False),
                        json.dumps(mod_files, ensure_ascii=False),
                    ),
                )
                parsed += 1
        return {"scanned": len(candidates), "parsed": parsed}

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.id, p.name, p.primary_folder, p.folders_json, p.updated_at,
                       COUNT(c.id) AS conversation_count,
                       MAX(c.updated_at) AS last_active_at
                FROM projects p
                LEFT JOIN conversations c
                    ON c.project_id = p.id AND c.archived = 0 AND c.parent_conversation_id = ''
                GROUP BY p.id
                ORDER BY (last_active_at IS NULL), last_active_at DESC, p.updated_at DESC
                """
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "primary_folder": r["primary_folder"],
                    "folders": json.loads(r["folders_json"] or "[]"),
                    "conversation_count": int(r["conversation_count"] or 0),
                    "last_active_at": r["last_active_at"] or "",
                }
            )
        return out

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        if not project_id:
            return None
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT id, name, primary_folder, folders_json FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
        if not r:
            return None
        return {
            "id": r["id"],
            "name": r["name"],
            "primary_folder": r["primary_folder"],
            "folders": json.loads(r["folders_json"] or "[]"),
        }

    def _row_to_conv_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "project_id": r["project_id"] or "",
            "project_name": r["project_name"] or "",
            "title": r["title"] or "(未命名会话)",
            "summary": r["summary"] or "",
            "run_state": r["run_state"] or "RUN_STATE_IDLE",
            "model": r["model"] or "",
            "created_at": r["created_at"] or "",
            "updated_at": r["updated_at"] or "",
            "step_count": int(r["step_count"] or 0),
            "context": json.loads(r["context_json"] or "{}"),
            "modified_files": json.loads(r["modified_files_json"] or "[]"),
            "pinned": bool(r["pinned"]),
            "starred": bool(r["starred"]),
            "archived": bool(r["archived"]),
            "tags": json.loads(r["tags_json"] or "[]"),
            "parent_conversation_id": r["parent_conversation_id"] or "",
        }

    def list_conversations(
        self,
        *,
        project_id: Optional[str] = None,
        query: Optional[str] = None,
        run_state: Optional[str] = None,
        include_archived: bool = False,
        include_children: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if not include_archived:
            clauses.append("archived = 0")
        if not include_children:
            clauses.append("(parent_conversation_id = '' OR parent_conversation_id IS NULL)")
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if run_state:
            clauses.append("run_state = ?")
            params.append(run_state)
        if query:
            like = f"%{query.strip()}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR project_name LIKE ?)")
            params.extend([like, like, like])

        sql = f"""
            SELECT * FROM conversations
            WHERE {' AND '.join(clauses)}
            ORDER BY pinned DESC, starred DESC, (run_state = 'RUN_STATE_RUNNING') DESC, updated_at DESC
            LIMIT ? OFFSET ?
        """
        params.extend([min(max(limit, 1), 200), max(offset, 0)])

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_conv_dict(r) for r in rows]

    def list_grouped_by_project(
        self,
        *,
        per_project: int = 3,
        query: Optional[str] = None,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        """Group desktop conversations by project (Antigravity sidebar layout).

        Returns projects ordered by latest activity, each carrying its latest `per_project`
        conversations plus total/running counts, plus an '其他会话' bucket for ungrouped threads.
        """
        projects = self.list_projects()
        proj_by_id = {p["id"]: p for p in projects}

        clauses = ["(parent_conversation_id = '' OR parent_conversation_id IS NULL)"]
        params: list[Any] = []
        if not include_archived:
            clauses.append("archived = 0")
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR project_name LIKE ?)")
            params.extend([like, like, like])

        sql = f"""
            SELECT * FROM conversations
            WHERE {' AND '.join(clauses)}
            ORDER BY pinned DESC, starred DESC, (run_state = 'RUN_STATE_RUNNING') DESC, updated_at DESC
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        buckets: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            conv = self._row_to_conv_dict(r)
            pid = conv["project_id"] if conv["project_id"] in proj_by_id else "__ungrouped__"
            buckets.setdefault(pid, []).append(conv)

        groups: list[dict[str, Any]] = []
        cap = max(1, min(per_project, 20))
        for pid, items in buckets.items():
            if not items:
                continue
            p_info = proj_by_id.get(pid)
            running_cnt = sum(1 for c in items if c.get("run_state") == "RUN_STATE_RUNNING")
            latest_ts = max((c.get("updated_at") or "" for c in items), default="")
            groups.append(
                {
                    "project_id": "" if pid == "__ungrouped__" else pid,
                    "project_name": p_info["name"] if p_info else "其他会话",
                    "primary_folder": p_info["primary_folder"] if p_info else "",
                    "total_count": len(items),
                    "running_count": running_cnt,
                    "last_active_at": latest_ts,
                    "has_more": len(items) > cap,
                    "conversations": items[:cap],
                }
            )

        # Sort groups: running first, then non-ungrouped by latest activity, ungrouped last unless running
        groups.sort(
            key=lambda g: (
                g["running_count"] > 0,
                g["project_id"] != "",
                g["last_active_at"],
            ),
            reverse=True,
        )
        return groups

    def set_run_state(self, conversation_id: str, run_state: str, *, touch_updated: bool = False) -> None:
        """Immediately update cached run_state in SQLite so finished threads stop pulsing."""
        if not conversation_id or not run_state:
            return
        with self._lock, self._connect() as conn:
            if touch_updated:
                from datetime import datetime, timezone
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                conn.execute(
                    """
                    UPDATE conversations
                    SET run_state = ?,
                        updated_at = CASE WHEN ? > updated_at THEN ? ELSE updated_at END
                    WHERE id = ?
                    """,
                    (run_state, now_iso, now_iso, conversation_id),
                )
            else:
                conn.execute(
                    "UPDATE conversations SET run_state = ? WHERE id = ?",
                    (run_state, conversation_id),
                )

    def update_conversation_annotations(
        self, conversation_id: str, annotations: dict[str, Any]
    ) -> None:
        """Immediately persist local title/pinned/starred/archived changes into SQLite."""
        sets: list[str] = []
        params: list[Any] = []
        if "title" in annotations and annotations["title"] is not None:
            sets.append("title = ?")
            params.append(str(annotations["title"]).strip())
        if "pinned" in annotations and annotations["pinned"] is not None:
            sets.append("pinned = ?")
            params.append(1 if annotations["pinned"] else 0)
        if "starred" in annotations and annotations["starred"] is not None:
            sets.append("starred = ?")
            params.append(1 if annotations["starred"] else 0)
        if "archived" in annotations and annotations["archived"] is not None:
            sets.append("archived = ?")
            params.append(1 if annotations["archived"] else 0)
        if not sets:
            return
        params.append(conversation_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE conversations SET {', '.join(sets)} WHERE id = ?",
                params,
            )

    def get_conversation(self, conversation_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
        if not r:
            return None
        return self._row_to_conv_dict(r)

    def get_steps(
        self,
        conversation_id: str,
        *,
        after_step: int = -1,
        limit: int = 200,
        include_full: bool = False,
    ) -> dict[str, Any]:
        """Read normalized steps incrementally (after_step) plus fresh context metrics."""
        t_path = (
            self.settings.brain_dir
            / conversation_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
        raw_rows = read_jsonl(t_path)
        if not raw_rows:
            return {
                "conversation_id": conversation_id,
                "steps": [],
                "latest_step_index": after_step,
                "total_raw_steps": 0,
                "context": compute_context_metrics([]),
                "modified_files": [],
                "live_activity": None,
            }

        ctx = compute_context_metrics(raw_rows)
        mod_files = extract_modified_files(raw_rows)
        live_activity = extract_live_activity(raw_rows)

        filtered = [r for r in raw_rows if int(r.get("step_index", -1)) > after_step]
        if limit > 0 and len(filtered) > limit:
            filtered = filtered[-limit:]

        if include_full and filtered:
            wanted = {int(r["step_index"]) for r in filtered if "step_index" in r}
            filtered = hydrate_full_rows(filtered, t_path, only_indices=wanted)

        steps: list[dict[str, Any]] = []
        for r in filtered:
            norm = normalize_step(r)
            if norm is not None:
                steps.append(norm)

        latest_idx = int(raw_rows[-1].get("step_index", after_step))
        return {
            "conversation_id": conversation_id,
            "steps": steps,
            "latest_step_index": latest_idx,
            "total_raw_steps": len(raw_rows),
            "context": ctx,
            "modified_files": mod_files,
            "live_activity": live_activity,
        }

    def save_attachment_record(self, record: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO attachments (
                    id, conversation_id, project_id, filename, stored_path,
                    thumb_path, mime_type, size_bytes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["id"],
                    record.get("conversation_id", ""),
                    record.get("project_id", ""),
                    record["filename"],
                    record["stored_path"],
                    record.get("thumb_path", ""),
                    record.get("mime_type", "application/octet-stream"),
                    int(record.get("size_bytes", 0)),
                    record["created_at"],
                ),
            )

    def get_attachment_record(self, attachment_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM attachments WHERE id = ?",
                (attachment_id,),
            ).fetchone()
        return dict(r) if r else None

    def get_counts(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            c_cnt = conn.execute(
                "SELECT COUNT(*) FROM conversations WHERE archived = 0 AND (parent_conversation_id = '' OR parent_conversation_id IS NULL)"
            ).fetchone()[0]
            p_cnt = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {"conversations": int(c_cnt), "projects": int(p_cnt)}
