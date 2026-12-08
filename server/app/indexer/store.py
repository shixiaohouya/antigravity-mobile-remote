"""SQLite incremental index over Antigravity desktop conversations and projects.

Uses 1 persistent write connection + a bounded pool of read-only WAL connections (zero FD leaks,
true concurrent WAL reads), diff-gated upserts (zero idle USB SSD write amplification), window
function top-N project grouping, and an embedded O(delta) `TranscriptTailEngine`.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from app.config import Settings
from app.indexer.tail_engine import TranscriptTailEngine
from app.json_fast import dumps_str, loads_bytes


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


def _sqlite_ro_uri(path: Path) -> str:
    quoted = urllib.parse.quote(str(path), safe="/")
    return f"file:{quoted}?mode=ro"


class ConversationIndexStore:
    """Thread-safe WAL SQLite store with bounded persistent connections & O(delta) transcript tailing."""

    MAX_READ_POOL = 4

    def __init__(self, settings: Settings, *, tail_engine: Optional[TranscriptTailEngine] = None) -> None:
        self.settings = settings
        self.db_path = settings.db_path
        self.tail_engine = tail_engine or TranscriptTailEngine(settings.brain_dir, max_entries=32)
        self._write_lock = threading.RLock()
        self._pool_lock = threading.Lock()
        self._read_pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(
            maxsize=self.MAX_READ_POOL
        )
        self._all_read_conns: list[sqlite3.Connection] = []
        self._closed = False
        self._write_conn: Optional[sqlite3.Connection] = None

        # Monotonic revision bumped strictly when DB content changes (powers ETag / snapshot cache)
        self._revision: int = 1
        # Fingerprints for zero-write idle syncs
        self._projects_sig: tuple[tuple[str, int, int], ...] = ()
        self._projects_cache: dict[str, dict[str, Any]] = {}
        self._conv_live_sig: dict[str, tuple[Any, ...]] = {}
        self._last_data_version: Optional[int] = None
        # Lightweight diagnostic counters for verification & regression tests
        self.stats: dict[str, int] = {
            "project_upserts": 0,
            "project_sync_skips": 0,
            "conv_upserts": 0,
            "conv_upsert_skips": 0,
            "transcript_upserts": 0,
            "external_db_reloads": 0,
        }

        self._init_db()
        self._warm_live_sig_cache()

    @property
    def revision(self) -> int:
        return self._revision

    def _bump_revision(self) -> None:
        self._revision += 1

    def _open_write_conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA cache_size=-32000;")
        conn.execute("PRAGMA mmap_size=67108864;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA wal_autocheckpoint=400;")
        conn.execute("PRAGMA journal_size_limit=4194304;")
        return conn

    def _open_read_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            _sqlite_ro_uri(self.db_path), uri=True, timeout=10.0, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA cache_size=-16000;")
        conn.execute("PRAGMA mmap_size=67108864;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def _ensure_write_conn_locked(self) -> sqlite3.Connection:
        if self._write_conn is None:
            self._write_conn = self._open_write_conn()
            self._last_data_version = None
        return self._write_conn

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._ensure_write_conn_locked()
            try:
                yield conn
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            if not self.db_path.exists():
                raise RuntimeError("ConversationIndexStore is closed")
            ephemeral_conn = self._open_read_conn()
            try:
                yield ephemeral_conn
            finally:
                try:
                    ephemeral_conn.close()
                except sqlite3.Error:
                    pass
            return
        conn: Optional[sqlite3.Connection] = None
        ephemeral = False
        try:
            conn = self._read_pool.get_nowait()
        except queue.Empty:
            with self._pool_lock:
                if len(self._all_read_conns) < self.MAX_READ_POOL and not self._closed:
                    conn = self._open_read_conn()
                    self._all_read_conns.append(conn)
            if conn is None:
                try:
                    conn = self._read_pool.get(timeout=0.25)
                except queue.Empty:
                    conn = self._open_read_conn()
                    ephemeral = True
        try:
            yield conn
        finally:
            if ephemeral or self._closed:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            else:
                try:
                    self._read_pool.put_nowait(conn)
                except queue.Full:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    def close(self, *, checkpoint: bool = True) -> None:
        """Close all pooled SQLite connections cleanly and optionally truncate the WAL file."""
        with self._pool_lock:
            self._closed = True
            while True:
                try:
                    self._read_pool.get_nowait()
                except queue.Empty:
                    break
            for rconn in self._all_read_conns:
                try:
                    rconn.close()
                except sqlite3.Error:
                    pass
            self._all_read_conns.clear()

        with self._write_lock:
            if self._write_conn is not None:
                if checkpoint:
                    try:
                        self._write_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    except sqlite3.Error:
                        pass
                try:
                    self._write_conn.close()
                except sqlite3.Error:
                    pass
                self._write_conn = None
                self._last_data_version = None

    def open_connection_count(self) -> int:
        """Return total persistent SQLite connection count held by this store."""
        with self._pool_lock:
            rc = len(self._all_read_conns)
        return rc + (1 if self._write_conn is not None else 0)

    def _init_db(self) -> None:
        with self._write_tx() as conn:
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
                CREATE INDEX IF NOT EXISTS idx_conv_active_sort
                    ON conversations(archived, parent_conversation_id, pinned DESC, starred DESC, updated_at DESC);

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

    @staticmethod
    def _row_to_live_sig(r: sqlite3.Row) -> tuple[Any, ...]:
        return (
            str(r["project_id"] or ""),
            str(r["project_name"] or ""),
            str(r["title"] or ""),
            str(r["summary"] or ""),
            str(r["run_state"] or "RUN_STATE_IDLE"),
            str(r["created_at"] or ""),
            str(r["updated_at"] or ""),
            str(r["transcript_path"] or ""),
            int(r["pinned"] or 0),
            int(r["starred"] or 0),
            int(r["archived"] or 0),
            str(r["tags_json"] or "[]"),
            str(r["parent_conversation_id"] or ""),
        )

    def _warm_live_sig_cache_locked(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            """
            SELECT id, project_id, project_name, title, summary, run_state,
                   created_at, updated_at, transcript_path,
                   pinned, starred, archived, tags_json, parent_conversation_id
            FROM conversations
            """
        ).fetchall()
        self._conv_live_sig = {str(r["id"]): self._row_to_live_sig(r) for r in rows}

    def _warm_live_sig_cache(self) -> None:
        with self._write_lock:
            conn = self._ensure_write_conn_locked()
            self._warm_live_sig_cache_locked(conn)
            try:
                self._last_data_version = int(
                    conn.execute("PRAGMA data_version").fetchone()[0]
                )
            except sqlite3.Error:
                self._last_data_version = None

    def _sync_external_db_changes_locked(self) -> bool:
        """Detect external SQLite commits via PRAGMA data_version (~1-2us) and invalidate stale caches."""
        conn = self._ensure_write_conn_locked()
        try:
            dv = int(conn.execute("PRAGMA data_version").fetchone()[0])
        except sqlite3.Error:
            return False
        if self._last_data_version is None:
            self._last_data_version = dv
            return False
        if dv != self._last_data_version:
            self._last_data_version = dv
            self._projects_sig = None
            self._projects_cache.clear()
            self._warm_live_sig_cache_locked(conn)
            self.stats["external_db_reloads"] += 1
            self._bump_revision()
            return True
        return False

    def sync_projects(self) -> dict[str, dict[str, Any]]:
        """Read ~/.gemini/config/projects/*.json and upsert ONLY when files changed on disk."""
        projects_dir = self.settings.projects_dir
        if not projects_dir.exists():
            return {}

        entries: list[tuple[str, int, int, Path]] = []
        try:
            for path in projects_dir.glob("*.json"):
                try:
                    st = path.stat()
                except OSError:
                    continue
                entries.append((path.name, st.st_mtime_ns, st.st_size, path))
        except OSError:
            return dict(self._projects_cache)

        entries.sort(key=lambda x: x[0])
        sig = tuple((nm, mt, sz) for nm, mt, sz, _ in entries)
        with self._write_lock:
            self._sync_external_db_changes_locked()
            if sig == self._projects_sig and (self._projects_cache or not sig):
                self.stats["project_sync_skips"] += 1
                return dict(self._projects_cache)

        projects_map: dict[str, dict[str, Any]] = {}
        rows_to_upsert: list[tuple[Any, ...]] = []
        for _nm, mt_ns, _sz, path in entries:
            try:
                raw = loads_bytes(path.read_bytes())
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("id") or path.stem)
            name = str(raw.get("name") or pid)
            resources = (raw.get("projectResources") or {}).get("resources") or []
            folders = _extract_resource_folders(resources)
            primary = folders[0] if folders else ""
            mtime = mt_ns / 1_000_000_000.0
            item = {
                "id": pid,
                "name": name,
                "primary_folder": primary,
                "folders": folders,
                "updated_at": mtime,
            }
            projects_map[pid] = item
            prev = self._projects_cache.get(pid)
            if (
                prev is None
                or prev["name"] != name
                or prev["primary_folder"] != primary
                or prev["folders"] != folders
                or abs(float(prev["updated_at"]) - mtime) > 1e-6
            ):
                rows_to_upsert.append((pid, name, primary, dumps_str(folders), mtime))

        with self._write_lock:
            if rows_to_upsert:
                with self._write_tx() as conn:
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
                self.stats["project_upserts"] += len(rows_to_upsert)
                self._projects_sig = sig
                self._projects_cache = projects_map
                self._bump_revision()
            else:
                self._projects_sig = sig
                self._projects_cache = projects_map
        return dict(projects_map)

    def merge_live_conversations(
        self,
        live_items: list[dict[str, Any]],
        projects_map: Optional[dict[str, dict[str, Any]]] = None,
    ) -> int:
        """Merge authoritative metadata from ConversationService, writing ONLY changed rows.

        Returns the number of valid `live_items` processed (preserves online-mode semantics for callers).
        """
        if not live_items:
            return 0
        if projects_map is None:
            projects_map = (
                dict(self._projects_cache)
                if self._projects_cache
                else {p["id"]: p for p in self.list_projects()}
            )

        processed = 0
        skipped = 0
        to_write: list[tuple[Any, ...]] = []
        batch_sigs: dict[str, tuple[Any, ...]] = {}

        with self._write_lock:
            self._sync_external_db_changes_locked()
            # Hydrate authoritative DB signatures for rows evicted from cache (e.g. by sync_transcripts)
            missing_cids = list(
                dict.fromkeys(
                    cid
                    for item in live_items
                    if (cid := str(item.get("id", "")).strip())
                    and cid not in self._conv_live_sig
                )
            )
            if missing_cids:
                rconn = self._ensure_write_conn_locked()
                for i in range(0, len(missing_cids), 400):
                    chunk = missing_cids[i : i + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    db_rows = rconn.execute(
                        f"""
                        SELECT id, project_id, project_name, title, summary, run_state,
                               created_at, updated_at, transcript_path,
                               pinned, starred, archived, tags_json, parent_conversation_id
                        FROM conversations
                        WHERE id IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    for r in db_rows:
                        self._conv_live_sig[str(r["id"])] = self._row_to_live_sig(r)

            for item in live_items:
                cid = str(item.get("id", "")).strip()
                if not cid:
                    continue
                processed += 1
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
                tags_json = dumps_str(tags)
                parent_id = extract_parent_conversation_id(item)

                prev = batch_sigs.get(cid)
                if prev is None:
                    prev = self._conv_live_sig.get(cid)
                # Avoid redundant transcript_path.exists() syscall when already recorded
                if prev is not None and prev[7]:
                    t_path_str = prev[7]
                else:
                    transcript_path = (
                        self.settings.brain_dir
                        / cid
                        / ".system_generated"
                        / "logs"
                        / "transcript.jsonl"
                    )
                    t_path_str = str(transcript_path) if transcript_path.exists() else ""

                if prev is not None:
                    eff_sig = (
                        project_id or prev[0],
                        project_name or prev[1],
                        title or prev[2],
                        summary or prev[3],
                        run_state,
                        created_at or prev[5],
                        updated_at if updated_at > prev[6] else prev[6],
                        t_path_str or prev[7],
                        pinned,
                        starred,
                        archived,
                        tags_json,
                        parent_id or prev[12],
                    )
                    if eff_sig == prev:
                        skipped += 1
                        continue
                else:
                    eff_sig = (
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
                        tags_json,
                        parent_id,
                    )

                to_write.append(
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
                        tags_json,
                        parent_id,
                    )
                )
                batch_sigs[cid] = eff_sig

            if to_write:
                with self._write_tx() as conn:
                    conn.executemany(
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
                        to_write,
                    )
                for cid, sig_val in batch_sigs.items():
                    self._conv_live_sig[cid] = sig_val
                self.stats["conv_upserts"] += len(to_write)
                self._bump_revision()
            if skipped:
                self.stats["conv_upsert_skips"] += skipped

        return processed

    def prune_non_live_conversations(self, authoritative_live_ids: set[str]) -> list[str]:
        """Remove stale subagent/orphan/deleted rows not present in full desktop ListConversations."""
        if not authoritative_live_ids:
            return []
        with self._write_lock:
            self._sync_external_db_changes_locked()
            stale_ids: list[str] = []
            with self._write_tx() as conn:
                existing_ids = [
                    str(row["id"]) for row in conn.execute("SELECT id FROM conversations").fetchall()
                ]
                stale_ids = [cid for cid in existing_ids if cid not in authoritative_live_ids]
                if not stale_ids:
                    return []
                chunk_size = 400
                for i in range(0, len(stale_ids), chunk_size):
                    chunk = stale_ids[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM conversations WHERE id IN ({placeholders})",
                        chunk,
                    )
            for cid in stale_ids:
                self._conv_live_sig.pop(cid, None)
                self.tail_engine.invalidate(cid)
            self._bump_revision()
            return stale_ids

    def sync_transcripts(
        self,
        only_conversation_id: Optional[str] = None,
        *,
        only_existing: bool = False,
    ) -> dict[str, int]:
        """Incrementally index modified transcript.jsonl files using single-stat + TranscriptTailEngine."""
        brain_dir = self.settings.brain_dir
        if not brain_dir.exists():
            return {"scanned": 0, "parsed": 0}

        with self._read_conn() as conn:
            if only_conversation_id:
                row = conn.execute(
                    "SELECT id, transcript_mtime_ns, transcript_size, title, parent_conversation_id "
                    "FROM conversations WHERE id = ?",
                    (only_conversation_id,),
                ).fetchone()
                existing: dict[str, tuple[int, int, str, str]] = (
                    {
                        row["id"]: (
                            int(row["transcript_mtime_ns"] or 0),
                            int(row["transcript_size"] or 0),
                            str(row["title"] or ""),
                            str(row["parent_conversation_id"] or ""),
                        )
                    }
                    if row
                    else {}
                )
            else:
                existing = {
                    row["id"]: (
                        int(row["transcript_mtime_ns"] or 0),
                        int(row["transcript_size"] or 0),
                        str(row["title"] or ""),
                        str(row["parent_conversation_id"] or ""),
                    )
                    for row in conn.execute(
                        "SELECT id, transcript_mtime_ns, transcript_size, title, parent_conversation_id "
                        "FROM conversations"
                    )
                }

        # Build candidate (cid, path) pairs without double-statting via .exists()
        to_check: list[tuple[str, Path]] = []
        if only_conversation_id:
            to_check.append(
                (
                    only_conversation_id,
                    brain_dir
                    / only_conversation_id
                    / ".system_generated"
                    / "logs"
                    / "transcript.jsonl",
                )
            )
        elif only_existing:
            for cid, meta_tuple in existing.items():
                if meta_tuple[3]:
                    continue
                to_check.append(
                    (cid, brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl")
                )
        else:
            for t_path in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
                to_check.append((t_path.parent.parent.parent.name, t_path))

        scanned = 0
        pending_writes: list[tuple[Any, ...]] = []
        touched_cids: list[str] = []

        for cid, t_path in to_check:
            prev = existing.get(cid)
            if only_existing and prev is None:
                continue
            if prev and prev[3]:
                continue
            try:
                st = t_path.stat()
            except OSError:
                continue
            scanned += 1
            mtime_ns = st.st_mtime_ns
            size = st.st_size
            if prev and prev[0] == mtime_ns and prev[1] == size:
                continue

            snap = self.tail_engine.get_index_snapshot(cid)
            if snap is None:
                continue
            ctx = snap["context"]
            pending_writes.append(
                (
                    cid,
                    snap["title"],
                    snap["summary"],
                    str(ctx.get("model") or ""),
                    snap["created_at"],
                    snap["updated_at"],
                    int(snap["step_count"]),
                    snap["transcript_path"],
                    int(snap["mtime_ns"]),
                    int(snap["size"]),
                    dumps_str(ctx),
                    dumps_str(snap["modified_files"]),
                )
            )
            touched_cids.append(cid)

        if pending_writes:
            with self._write_lock:
                with self._write_tx() as conn:
                    conn.executemany(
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
                        pending_writes,
                    )
                for cid in touched_cids:
                    self._conv_live_sig.pop(cid, None)
                self.stats["transcript_upserts"] += len(pending_writes)
                self._bump_revision()

        return {"scanned": scanned, "parsed": len(pending_writes)}

    def list_projects(self) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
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
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "primary_folder": r["primary_folder"],
                "folders": loads_bytes(r["folders_json"] or "[]"),
                "conversation_count": int(r["conversation_count"] or 0),
                "last_active_at": r["last_active_at"] or "",
            }
            for r in rows
        ]

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        if not project_id:
            return None
        cached = self._projects_cache.get(project_id)
        if cached is not None:
            return {
                "id": cached["id"],
                "name": cached["name"],
                "primary_folder": cached["primary_folder"],
                "folders": list(cached["folders"]),
            }
        with self._read_conn() as conn:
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
            "folders": loads_bytes(r["folders_json"] or "[]"),
        }

    def _row_to_conv_dict(self, r: sqlite3.Row, *, slim: bool = False) -> dict[str, Any]:
        if slim:
            ctx_raw = r["context_json"] or "{}"
            try:
                ctx_obj = loads_bytes(ctx_raw)
                ctx_pct = ctx_obj.get("context_used_percent", 0.0) if isinstance(ctx_obj, dict) else 0.0
            except ValueError:
                ctx_pct = 0.0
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
                "context_used_percent": ctx_pct,
                "pinned": bool(r["pinned"]),
                "starred": bool(r["starred"]),
                "archived": bool(r["archived"]),
                "parent_conversation_id": r["parent_conversation_id"] or "",
            }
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
            "context": loads_bytes(r["context_json"] or "{}"),
            "modified_files": loads_bytes(r["modified_files_json"] or "[]"),
            "pinned": bool(r["pinned"]),
            "starred": bool(r["starred"]),
            "archived": bool(r["archived"]),
            "tags": loads_bytes(r["tags_json"] or "[]"),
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
        slim: bool = False,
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

        cols = (
            "id, project_id, project_name, title, summary, run_state, model, "
            "created_at, updated_at, step_count, context_json, pinned, starred, "
            "archived, parent_conversation_id"
            if slim
            else "*"
        )
        sql = f"""
            SELECT {cols} FROM conversations
            WHERE {' AND '.join(clauses)}
            ORDER BY pinned DESC, starred DESC, (run_state = 'RUN_STATE_RUNNING') DESC, updated_at DESC
            LIMIT ? OFFSET ?
        """
        params.extend([min(max(limit, 1), 200), max(offset, 0)])

        with self._read_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_conv_dict(r, slim=slim) for r in rows]

    def list_grouped_by_project(
        self,
        *,
        per_project: int = 3,
        query: Optional[str] = None,
        include_archived: bool = False,
        slim: bool = False,
    ) -> list[dict[str, Any]]:
        """Group conversations by project via SQLite window functions (only materializes top-N rows)."""
        cap = max(1, min(per_project, 20))
        clauses = ["(c.parent_conversation_id = '' OR c.parent_conversation_id IS NULL)"]
        params: list[Any] = []
        if not include_archived:
            clauses.append("c.archived = 0")
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(c.title LIKE ? OR c.summary LIKE ? OR c.project_name LIKE ?)")
            params.extend([like, like, like])

        extra_cols = (
            ""
            if slim
            else ", c.modified_files_json, c.tags_json"
        )
        sql = f"""
            WITH scoped AS (
                SELECT
                    c.id, c.project_id, c.project_name, c.title, c.summary, c.run_state,
                    c.model, c.created_at, c.updated_at, c.step_count, c.context_json,
                    c.pinned, c.starred, c.archived, c.parent_conversation_id
                    {extra_cols},
                    COALESCE(p.id, '__ungrouped__') AS bucket_id,
                    COALESCE(p.name, '其他会话') AS bucket_name,
                    COALESCE(p.primary_folder, '') AS bucket_folder
                FROM conversations c
                LEFT JOIN projects p ON p.id = c.project_id
                WHERE {' AND '.join(clauses)}
            ),
            ranked AS (
                SELECT
                    *,
                    ROW_NUMBER() OVER (
                        PARTITION BY bucket_id
                        ORDER BY pinned DESC, starred DESC, (run_state = 'RUN_STATE_RUNNING') DESC, updated_at DESC
                    ) AS _rn,
                    COUNT(*) OVER (PARTITION BY bucket_id) AS _total_cnt,
                    SUM(CASE WHEN run_state = 'RUN_STATE_RUNNING' THEN 1 ELSE 0 END)
                        OVER (PARTITION BY bucket_id) AS _running_cnt,
                    MAX(updated_at) OVER (PARTITION BY bucket_id) AS _latest_ts
                FROM scoped
            )
            SELECT * FROM ranked
            WHERE _rn <= ?
            ORDER BY
                (_running_cnt > 0) DESC,
                (bucket_id != '__ungrouped__') DESC,
                _latest_ts DESC,
                bucket_id ASC,
                _rn ASC
        """
        params.append(cap)
        with self._read_conn() as conn:
            rows = conn.execute(sql, params).fetchall()

        groups: list[dict[str, Any]] = []
        by_bucket: dict[str, dict[str, Any]] = {}
        for r in rows:
            bid = str(r["bucket_id"])
            grp = by_bucket.get(bid)
            if grp is None:
                total_cnt = int(r["_total_cnt"] or 0)
                grp = {
                    "project_id": "" if bid == "__ungrouped__" else bid,
                    "project_name": str(r["bucket_name"] or "其他会话"),
                    "primary_folder": str(r["bucket_folder"] or ""),
                    "total_count": total_cnt,
                    "running_count": int(r["_running_cnt"] or 0),
                    "last_active_at": str(r["_latest_ts"] or ""),
                    "has_more": total_cnt > cap,
                    "conversations": [],
                }
                by_bucket[bid] = grp
                groups.append(grp)
            grp["conversations"].append(self._row_to_conv_dict(r, slim=slim))
        return groups

    def get_bootstrap_data(
        self,
        *,
        limit: int = 100,
        per_project: int = 3,
        query: Optional[str] = None,
    ) -> dict[str, Any]:
        """Single-pass deduplicated slim snapshot replacing 4 overlapping HomeView requests."""
        projects = self.list_projects()
        recent = self.list_conversations(query=query, slim=True, limit=limit)
        groups_full = self.list_grouped_by_project(
            per_project=per_project, query=query, slim=True
        )
        uniq: dict[str, dict[str, Any]] = {}
        for c in recent:
            uniq[c["id"]] = c
        compact_groups: list[dict[str, Any]] = []
        for g in groups_full:
            ids: list[str] = []
            for c in g["conversations"]:
                uniq.setdefault(c["id"], c)
                ids.append(c["id"])
            compact_groups.append(
                {
                    "project_id": g["project_id"],
                    "project_name": g["project_name"],
                    "primary_folder": g["primary_folder"],
                    "total_count": g["total_count"],
                    "running_count": g["running_count"],
                    "last_active_at": g["last_active_at"],
                    "has_more": g["has_more"],
                    "conversation_ids": ids,
                }
            )
        counts = self.get_counts()
        return {
            "revision": self._revision,
            "projects": projects,
            "conversations": list(uniq.values()),
            "recent_ids": [c["id"] for c in recent],
            "groups": compact_groups,
            "counts": counts,
        }

    def set_run_state(
        self, conversation_id: str, run_state: str, *, touch_updated: bool = False
    ) -> None:
        """Immediately update cached run_state in SQLite when it actually changes."""
        if not conversation_id or not run_state:
            return
        with self._write_lock:
            prev = self._conv_live_sig.get(conversation_id)
            if not touch_updated and prev is not None and prev[4] == run_state:
                return
            now_iso = (
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                if touch_updated
                else ""
            )
            with self._write_tx() as conn:
                if touch_updated:
                    cur = conn.execute(
                        """
                        UPDATE conversations
                        SET run_state = ?,
                            updated_at = CASE WHEN ? > updated_at THEN ? ELSE updated_at END
                        WHERE id = ?
                        """,
                        (run_state, now_iso, now_iso, conversation_id),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE conversations SET run_state = ? WHERE id = ? AND run_state != ?",
                        (run_state, conversation_id, run_state),
                    )
                changed_rows = cur.rowcount
            if changed_rows > 0:
                if prev is not None:
                    lst = list(prev)
                    lst[4] = run_state
                    if touch_updated and now_iso > lst[6]:
                        lst[6] = now_iso
                    self._conv_live_sig[conversation_id] = tuple(lst)
                self._bump_revision()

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
        with self._write_lock:
            with self._write_tx() as conn:
                cur = conn.execute(
                    f"UPDATE conversations SET {', '.join(sets)} WHERE id = ?",
                    params,
                )
                changed_rows = cur.rowcount
            if changed_rows > 0:
                self._conv_live_sig.pop(conversation_id, None)
                self._bump_revision()

    def get_conversation(self, conversation_id: str) -> Optional[dict[str, Any]]:
        with self._read_conn() as conn:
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
        before_step: Optional[int] = None,
        limit: int = 200,
        include_full: bool = False,
        slim: bool = False,
        include_thinking: bool = True,
        include_modified_files: bool = True,
    ) -> dict[str, Any]:
        """Read normalized steps incrementally via O(delta) TranscriptTailEngine."""
        return self.tail_engine.get_steps(
            conversation_id,
            after_step=after_step,
            before_step=before_step,
            limit=limit,
            include_full=include_full,
            slim=slim,
            include_thinking=include_thinking,
            include_modified_files=include_modified_files,
        )

    def get_step_thinking(self, conversation_id: str, step_index: int) -> Optional[str]:
        return self.tail_engine.get_step_thinking(conversation_id, step_index)

    def get_referenced_paths(self, conversation_id: str) -> list[str]:
        return self.tail_engine.get_referenced_paths(conversation_id)

    def get_unfinished_spawned_children(
        self, conversation_id: str, *, max_candidates: int = 6
    ) -> list[dict[str, str]]:
        return self.tail_engine.get_unfinished_spawned_children(
            conversation_id, max_candidates=max_candidates
        )

    def get_latest_assistant_reply(self, conversation_id: str) -> str:
        return self.tail_engine.get_latest_assistant_reply(conversation_id)

    def save_attachment_record(self, record: dict[str, Any]) -> None:
        with self._write_tx() as conn:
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
        with self._read_conn() as conn:
            r = conn.execute(
                "SELECT * FROM attachments WHERE id = ?",
                (attachment_id,),
            ).fetchone()
        return dict(r) if r else None

    def has_any_conversations(self) -> bool:
        """O(1) check whether conversations table already holds at least one indexed row."""
        with self._read_conn() as conn:
            return conn.execute("SELECT 1 FROM conversations LIMIT 1").fetchone() is not None

    def get_counts(self) -> dict[str, int]:
        with self._read_conn() as conn:
            c_cnt = conn.execute(
                "SELECT COUNT(*) FROM conversations WHERE archived = 0 "
                "AND (parent_conversation_id = '' OR parent_conversation_id IS NULL)"
            ).fetchone()[0]
            p_cnt = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {"conversations": int(c_cnt), "projects": int(p_cnt)}
