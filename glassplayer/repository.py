"""Media/History/Root repository - every SQL statement lives here."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .database import Database


WATCHED_THRESHOLD = 0.96

MEDIA_FIELDS = (
    "path", "dir", "filename", "ext", "size", "mtime", "duration", "width",
    "height", "vcodec", "acodec", "title", "author", "description", "tags",
    "thumb", "created_at", "is_animated", "scan_root", "manual_title",
    "manual_author", "manual_description",
)


def row_to_media(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["is_animated"] = bool(data.get("is_animated"))
    data["watched"] = bool(data.get("watched", 0))
    data["position_ms"] = int(data.get("position_ms") or 0)
    data["play_count"] = int(data.get("play_count") or 0)
    # Convenience aliases used by widgets.
    data["has_progress"] = 0 < data["position_ms"] < max(1, data.get("duration_ms") or data.get("duration") or 0)
    return data


@dataclass
class ScanLogRow:
    root: str
    started_at: float
    finished_at: float | None = None
    added: int = 0
    updated: int = 0
    removed: int = 0
    skipped: int = 0
    error: str = ""


class MediaRepository:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- settings
    def get_all_settings(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self.db.query("SELECT key, value FROM settings")}

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # -------------------------------------------------------------- media CRUD
    def get_media(self, media_id: int) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT m.*, h.position_ms, h.duration_ms, h.play_count, h.finished, h.last_played_at, "
            "CASE WHEN h.finished=1 THEN 1 ELSE 0 END AS watched "
            "FROM media m LEFT JOIN history h ON h.media_id=m.id WHERE m.id=?",
            (media_id,),
        )
        return row_to_media(row)

    def get_media_by_path(self, path: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM media WHERE path=?", (path,))
        return row_to_media(row)

    def list_media(self, ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        if ids is not None:
            ids = list(ids)
            if not ids:
                return []
            marks = ",".join("?" for _ in ids)
            rows = self.db.query(f"SELECT * FROM media WHERE id IN ({marks})", ids)
        else:
            rows = self.db.query("SELECT * FROM media")
        return [row_to_media(r) for r in rows if r is not None]

    def insert_or_update_media(self, data: dict[str, Any]) -> tuple[int, bool]:
        """Insert a new media row or refresh an existing one.

        Returns ``(media_id, created)``.  Existing ``created_at`` and manual
        overrides are preserved; technical fields always refresh.
        """
        path = data["path"]
        existing = self.db.query_one("SELECT * FROM media WHERE path=?", (path,))
        now = time.time()
        if existing is None:
            payload = {field: data.get(field) for field in MEDIA_FIELDS}
            payload["created_at"] = data.get("created_at") or now
            payload["title"] = data.get("title") or os.path.splitext(os.path.basename(path))[0]
            payload["author"] = data.get("author") or "未知作者"
            for key in ("manual_title", "manual_author", "manual_description"):
                payload[key] = int(bool(data.get(key)))
            columns = ", ".join(MEDIA_FIELDS)
            marks = ", ".join("?" for _ in MEDIA_FIELDS)
            cur = self.db.execute(
                f"INSERT INTO media({columns}) VALUES({marks})",
                tuple(payload.get(f) or 0 if f in ("size", "mtime", "duration", "width", "height",
                                                     "is_animated", "manual_title", "manual_author",
                                                     "manual_description", "created_at")
                      else payload.get(f) if payload.get(f) is not None else ""
                      for f in MEDIA_FIELDS),
            )
            media_id = int(cur.lastrowid)
            self._sync_fts(media_id)
            return media_id, True

        media_id = int(existing["id"])
        update_fields = [
            "dir", "filename", "ext", "size", "mtime", "duration", "width", "height",
            "vcodec", "acodec", "is_animated", "scan_root",
        ]
        sets = []
        values: list[Any] = []
        for field in update_fields:
            if field in data:
                sets.append(f"{field}=?")
                values.append(data.get(field) or (0 if field in ("size", "mtime", "duration", "width",
                                                                  "height", "is_animated") else ""))
        for field in ("title", "author", "description", "tags", "thumb"):
            if field in data and data.get(field) is not None:
                manual = bool(existing.get(f"manual_{field}")) if field != "tags" and field != "thumb" else False
                if not manual:
                    sets.append(f"{field}=?")
                    values.append(data.get(field) or "")
        if sets:
            values.append(media_id)
            self.db.execute(f"UPDATE media SET {', '.join(sets)} WHERE id=?", tuple(values))
        self._sync_fts(media_id)
        return media_id, False

    def update_media(self, media_id: int, **fields: Any) -> None:
        allowed = set(MEDIA_FIELDS)
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        self.db.execute(f"UPDATE media SET {sets} WHERE id=?", (*updates.values(), media_id))
        self._sync_fts(media_id)

    def update_manual_metadata(self, media_id: int, title: str | None = None,
                               author: str | None = None, description: str | None = None,
                               tags: str | None = None) -> None:
        sets: list[str] = []
        values: list[Any] = []
        if title is not None:
            sets += ["title=?", "manual_title=1"]
            values.append(title.strip() or "未命名")
        if author is not None:
            sets += ["author=?", "manual_author=1"]
            values.append(author.strip() or "未知作者")
        if description is not None:
            sets += ["description=?", "manual_description=1"]
            values.append(description.strip())
        if tags is not None:
            sets += ["tags=?"]
            values.append(tags.strip())
        if not sets:
            return
        values.append(media_id)
        self.db.execute(f"UPDATE media SET {', '.join(sets)} WHERE id=?", tuple(values))
        if tags is not None:
            self.set_tags(media_id, tags)
        self._sync_fts(media_id)

    def delete_media(self, media_id: int) -> None:
        self.db.execute("DELETE FROM media WHERE id=?", (media_id,))
        if self.db.fts_available:
            try:
                self.db.execute("DELETE FROM media_fts WHERE rowid=?", (media_id,))
            except sqlite3.Error:
                pass

    def _sync_fts(self, media_id: int) -> None:
        if not self.db.fts_available:
            return
        row = self.db.query_one("SELECT id, title, filename, author, description, tags FROM media WHERE id=?",
                                (media_id,))
        with self.db.lock:
            try:
                self.db.conn.execute("DELETE FROM media_fts WHERE rowid=?", (media_id,))
                if row is not None:
                    self.db.conn.execute(
                        "INSERT INTO media_fts(rowid, title, filename, author, description, tags) "
                        "VALUES(?, ?, ?, ?, ?, ?)",
                        (media_id, row["title"], row["filename"], row["author"],
                         row["description"], row["tags"]),
                    )
                self.db.conn.commit()
            except sqlite3.Error:
                self.db.conn.rollback()

    def rebuild_fts(self) -> None:
        if not self.db.fts_available:
            return
        with self.db.lock:
            try:
                self.db.conn.execute("DELETE FROM media_fts")
                rows = self.db.conn.execute(
                    "SELECT id, title, filename, author, description, tags FROM media"
                ).fetchall()
                self.db.conn.executemany(
                    "INSERT INTO media_fts(rowid, title, filename, author, description, tags) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    [(r["id"], r["title"], r["filename"], r["author"], r["description"], r["tags"])
                     for r in rows],
                )
                self.db.conn.commit()
            except sqlite3.Error:
                self.db.conn.rollback()

    # ------------------------------------------------------------------- tags
    def set_tags(self, media_id: int, tags: str) -> None:
        names = sorted({part.strip() for part in tags.replace("，", ",").split(",") if part.strip()})
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM media_tag WHERE media_id=?", (media_id,))
            for name in names:
                conn.execute("INSERT OR IGNORE INTO tag(name) VALUES(?)", (name,))
                tag_id = conn.execute("SELECT id FROM tag WHERE name=?", (name,)).fetchone()[0]
                conn.execute("INSERT OR IGNORE INTO media_tag(media_id, tag_id) VALUES(?, ?)",
                             (media_id, tag_id))
            conn.execute("UPDATE media SET tags=? WHERE id=?", (", ".join(names), media_id))
        self._sync_fts(media_id)

    # ---------------------------------------------------------------- history
    def get_history(self, media_id: int) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM history WHERE media_id=?", (media_id,))
        return dict(row) if row else None

    def record_play_started(self, media_id: int, position_ms: int = 0, duration_ms: int = 0) -> None:
        now = time.time()
        media = self.get_media(media_id)
        if media is None:
            return
        duration_ms = duration_ms or int(media.get("duration") or 0)
        finished = 0
        if duration_ms and media.get("position_ms", 0) / duration_ms >= WATCHED_THRESHOLD:
            position_ms = 0
        self.db.execute(
            "INSERT INTO history(media_id, position_ms, duration_ms, play_count, finished, last_played_at) "
            "VALUES(?, ?, ?, 1, ?, ?) "
            "ON CONFLICT(media_id) DO UPDATE SET "
            "play_count=play_count+1, position_ms=?, "
            "duration_ms=COALESCE(NULLIF(excluded.duration_ms, 0), history.duration_ms), "
            "finished=0, last_played_at=excluded.last_played_at",
            (media_id, position_ms, duration_ms, finished, now, position_ms),
        )

    def save_progress(self, media_id: int, position_ms: int, duration_ms: int) -> None:
        now = time.time()
        position_ms = max(0, int(position_ms))
        duration_ms = max(0, int(duration_ms))
        existing = self.get_history(media_id)
        finished = 1 if duration_ms > 0 and position_ms / duration_ms >= WATCHED_THRESHOLD else 0
        if existing is None:
            self.db.execute(
                "INSERT INTO history(media_id, position_ms, duration_ms, play_count, finished, last_played_at) "
                "VALUES(?, ?, ?, 0, ?, ?)",
                (media_id, position_ms, duration_ms, finished, now),
            )
        else:
            self.db.execute(
                "UPDATE history SET position_ms=?, duration_ms=?, finished=?, last_played_at=? "
                "WHERE media_id=?",
                (position_ms, duration_ms, finished, now, media_id),
            )

    def mark_finished(self, media_id: int, duration_ms: int) -> None:
        self.save_progress(media_id, duration_ms, duration_ms)

    def clear_history(self) -> None:
        self.db.execute("DELETE FROM history")

    def delete_history(self, media_id: int) -> None:
        self.db.execute("DELETE FROM history WHERE media_id=?", (media_id,))

    def recent_history(self, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT m.*, h.position_ms, h.duration_ms, h.play_count, h.finished, h.last_played_at, "
            "CASE WHEN h.finished=1 THEN 1 ELSE 0 END AS watched "
            "FROM history h JOIN media m ON m.id=h.media_id "
            "WHERE h.last_played_at > 0 ORDER BY h.last_played_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [row_to_media(r) for r in rows if r is not None]

    def in_progress(self, minimum_ms: int = 5000) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT m.*, h.position_ms, h.duration_ms, h.play_count, h.finished, h.last_played_at, "
            "CASE WHEN h.finished=1 THEN 1 ELSE 0 END AS watched "
            "FROM history h JOIN media m ON m.id=h.media_id "
            "WHERE h.finished=0 AND h.position_ms>=? AND h.duration_ms>0 "
            "AND h.position_ms*1.0/h.duration_ms < ? "
            "ORDER BY h.last_played_at DESC",
            (minimum_ms, WATCHED_THRESHOLD),
        )
        return [row_to_media(r) for r in rows if r is not None]

    # ------------------------------------------------------------------ roots
    def list_roots(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.query("SELECT * FROM root ORDER BY path")]

    def add_root(self, path: str, depth: int = 3) -> int:
        path = os.path.normpath(os.path.abspath(path))
        self.db.execute("INSERT OR IGNORE INTO root(path, depth, enabled) VALUES(?, ?, 1)", (path, depth))
        row = self.db.query_one("SELECT id FROM root WHERE path=?", (path,))
        return int(row["id"])

    def remove_root(self, root_id: int) -> None:
        self.db.execute("DELETE FROM root WHERE id=?", (root_id,))

    def set_root_depth(self, root_id: int, depth: int) -> None:
        self.db.execute("UPDATE root SET depth=?, enabled=1 WHERE id=?", (depth, root_id))

    def root_exists(self, path: str) -> bool:
        return self.db.query_one("SELECT 1 FROM root WHERE path=?", (os.path.normpath(os.path.abspath(path)),)) is not None

    def touch_root_scan(self, root_id: int) -> None:
        self.db.execute("UPDATE root SET last_scan_at=? WHERE id=?", (time.time(), root_id))

    # ------------------------------------------------------------- scan log
    def start_scan_log(self, root: str) -> int:
        cur = self.db.execute("INSERT INTO scan_log(root, started_at) VALUES(?, ?)", (root, time.time()))
        return int(cur.lastrowid)

    def finish_scan_log(self, log_id: int, added: int, updated: int, removed: int, skipped: int = 0,
                        error: str = "") -> None:
        self.db.execute(
            "UPDATE scan_log SET finished_at=?, added=?, updated=?, removed=?, skipped=?, error=? WHERE id=?",
            (time.time(), added, updated, removed, skipped, error[:500], log_id),
        )

    def recent_scan_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.query("SELECT * FROM scan_log ORDER BY id DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------- statistics
    def stats(self) -> dict[str, int]:
        media_count = int(self.db.scalar("SELECT COUNT(*) FROM media", default=0))
        total_size = int(self.db.scalar("SELECT COALESCE(SUM(size), 0) FROM media", default=0))
        watched_count = int(self.db.scalar(
            "SELECT COUNT(*) FROM history h JOIN media m ON m.id=h.media_id "
            "WHERE h.finished=1 OR (h.duration_ms>0 AND h.position_ms*1.0/h.duration_ms>=?)",
            (WATCHED_THRESHOLD,), default=0,
        ))
        total_play_ms = int(self.db.scalar("SELECT COALESCE(SUM(duration), 0) FROM media", default=0))
        root_count = int(self.db.scalar("SELECT COUNT(*) FROM root", default=0))
        return {
            "media_count": media_count,
            "total_size": total_size,
            "watched_count": watched_count,
            "total_duration_ms": total_play_ms,
            "root_count": root_count,
        }

    # ------------------------------------------------------------------ search
    def search_media(
        self,
        *,
        query: str = "",
        formats: Sequence[str] | None = None,
        durations: Sequence[tuple[int | None, int | None]] | None = None,
        watched: str = "all",
        dirs: Sequence[str] | None = None,
        sort: str = "recent",
    ) -> list[dict[str, Any]]:
        """Filtered media search.  Uses FTS5 for >=3-character queries.

        Returns all matches (10k rows is small for SQLite); the grid model can
        page the result in memory without a second round trip.
        """
        where: list[str] = []
        params: list[Any] = []
        joins = "LEFT JOIN history h ON h.media_id=m.id"
        q = query.strip()
        if q:
            use_fts = self.db.fts_available and len(q) >= 3
            matched = False
            if use_fts:
                try:
                    fts_q = '"' + q.replace('"', '""') + '"'
                    ids = [r[0] for r in self.db.query(
                        "SELECT rowid FROM media_fts WHERE media_fts MATCH ?", (fts_q,)
                    )]
                    if ids:
                        marks = ",".join("?" for _ in ids)
                        where.append(f"m.id IN ({marks})")
                        params.extend(ids)
                    else:
                        where.append("0")
                    matched = True
                except sqlite3.Error:
                    matched = False
            if not matched:
                like = "%" + q.replace("%", "\\%").replace("_", "\\_") + "%"
                where.append(
                    "(m.title LIKE ? ESCAPE '\\' OR m.filename LIKE ? ESCAPE '\\' "
                    "OR m.author LIKE ? ESCAPE '\\' OR m.description LIKE ? ESCAPE '\\' "
                    "OR m.tags LIKE ? ESCAPE '\\')"
                )
                params.extend([like] * 5)
        if formats:
            marks = ",".join("?" for _ in formats)
            where.append(f"m.ext IN ({marks})")
            params.extend([f.lower() for f in formats])
        if durations:
            parts = []
            for lo, hi in durations:
                if lo is not None and hi is not None:
                    parts.append("(m.duration >= ? AND m.duration < ?)")
                    params.extend([lo, hi])
                elif lo is not None:
                    parts.append("m.duration >= ?")
                    params.append(lo)
                elif hi is not None:
                    parts.append("m.duration < ?")
                    params.append(hi)
            if parts:
                where.append("(" + " OR ".join(parts) + ")")
        if watched in ("watched", "finished"):
            where.append("(h.finished=1 OR (h.duration_ms>0 AND h.position_ms*1.0/h.duration_ms>=?))")
            params.append(WATCHED_THRESHOLD)
        elif watched in ("unwatched", "new"):
            where.append("h.media_id IS NULL")
        elif watched == "in_progress":
            where.append("(h.media_id IS NOT NULL AND h.finished=0 AND h.position_ms>0 "
                         "AND h.duration_ms>0 AND h.position_ms*1.0/h.duration_ms<?)")
            params.append(WATCHED_THRESHOLD)
        if dirs:
            marks = ",".join("?" for _ in dirs)
            where.append(f"m.dir IN ({marks})")
            params.extend([os.path.normpath(d) for d in dirs])
        order = {
            "recent": "COALESCE(h.last_played_at, 0) DESC, m.created_at DESC, m.id DESC",
            "added": "m.created_at DESC, m.id DESC",
            "filename": "m.filename COLLATE NOCASE ASC",
            "title": "m.title COLLATE NOCASE ASC",
            "size": "m.size DESC",
            "duration": "m.duration DESC",
        }.get(sort, "COALESCE(h.last_played_at, 0) DESC, m.created_at DESC, m.id DESC")
        sql = (
            "SELECT m.*, h.position_ms, h.duration_ms, h.play_count, h.finished, h.last_played_at, "
            "CASE WHEN h.finished=1 OR (h.duration_ms>0 AND h.position_ms*1.0/h.duration_ms>=?) "
            "THEN 1 ELSE 0 END AS watched "
            f"FROM media m {joins} "
            + ("WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY {order}"
        )
        rows = self.db.query(sql, (WATCHED_THRESHOLD, *params))
        return [row_to_media(r) for r in rows if r is not None]

    def library_dirs(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT dir, COUNT(*) AS count FROM media GROUP BY dir ORDER BY count DESC, dir ASC"
        )
        return [dict(r) for r in rows]

    def format_counts(self) -> list[tuple[str, int]]:
        rows = self.db.query("SELECT ext, COUNT(*) AS count FROM media GROUP BY ext ORDER BY count DESC")
        return [(str(r["ext"]), int(r["count"])) for r in rows]

    def filter_by_dir_prefix(self, prefix: str) -> list[dict[str, Any]]:
        norm = os.path.normpath(prefix)
        rows = self.db.query(
            "SELECT m.*, h.position_ms, h.duration_ms, h.play_count, h.finished, h.last_played_at, "
            "CASE WHEN h.finished=1 THEN 1 ELSE 0 END AS watched "
            "FROM media m LEFT JOIN history h ON h.media_id=m.id WHERE m.dir=?",
            (norm,),
        )
        return [row_to_media(r) for r in rows if r is not None]

