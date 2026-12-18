"""SQLite persistence layer for GlassPlayer."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence


SCHEMA_VERSION = 1


class DatabaseError(RuntimeError):
    """Raised when the persistence layer cannot be opened or upgraded."""


class Database:
    """Thread-safe wrapper around one SQLite connection.

    A single connection guarded by an RLock keeps writes serialized while
    allowing the scanner, thumbnail worker and UI to share the store.  WAL
    mode keeps readers from blocking the background writer.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.fts_available = True
        with self.lock:
            try:
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=NORMAL")
                self.conn.execute("PRAGMA foreign_keys=ON")
                self.conn.execute("PRAGMA cache_size=-8000")
                self.conn.execute("PRAGMA busy_timeout=8000")
            except sqlite3.Error as exc:
                raise DatabaseError(f"无法打开数据库：{exc}") from exc
            self._ensure_schema()

    # ------------------------------------------------------------------ schema
    def _ensure_schema(self) -> None:
        try:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS media (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE,
                    dir TEXT NOT NULL DEFAULT '',
                    filename TEXT NOT NULL DEFAULT '',
                    ext TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL DEFAULT 0,
                    mtime REAL NOT NULL DEFAULT 0,
                    duration INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    vcodec TEXT NOT NULL DEFAULT '',
                    acodec TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    thumb TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL DEFAULT 0,
                    is_animated INTEGER NOT NULL DEFAULT 0,
                    scan_root TEXT NOT NULL DEFAULT '',
                    manual_title INTEGER NOT NULL DEFAULT 0,
                    manual_author INTEGER NOT NULL DEFAULT 0,
                    manual_description INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_media_dir ON media(dir);
                CREATE INDEX IF NOT EXISTS idx_media_created ON media(created_at);
                CREATE INDEX IF NOT EXISTS idx_media_filename ON media(filename);
                CREATE INDEX IF NOT EXISTS idx_media_duration ON media(duration);

                CREATE TABLE IF NOT EXISTS history (
                    media_id INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
                    position_ms INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    play_count INTEGER NOT NULL DEFAULT 0,
                    finished INTEGER NOT NULL DEFAULT 0,
                    last_played_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_history_played ON history(last_played_at);

                CREATE TABLE IF NOT EXISTS tag (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS media_tag (
                    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
                    tag_id INTEGER NOT NULL REFERENCES tag(id) ON DELETE CASCADE,
                    PRIMARY KEY (media_id, tag_id)
                );

                CREATE TABLE IF NOT EXISTS root (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE,
                    depth INTEGER NOT NULL DEFAULT 3,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_scan_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at REAL NOT NULL DEFAULT 0,
                    finished_at REAL,
                    root TEXT NOT NULL DEFAULT '',
                    added INTEGER NOT NULL DEFAULT 0,
                    updated INTEGER NOT NULL DEFAULT 0,
                    removed INTEGER NOT NULL DEFAULT 0,
                    skipped INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self.conn.commit()
            try:
                self.conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5("
                    "title, filename, author, description, tags, tokenize='trigram')"
                )
                self.conn.commit()
                self.fts_available = True
            except sqlite3.OperationalError:
                # SQLite without FTS5/trigram still works using LIKE search.
                self.fts_available = False
                self.conn.rollback()
            now = time.time()
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('created_at', ?)",
                (str(now),),
            )
            self.conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"数据库初始化失败：{exc}") from exc

    # --------------------------------------------------------------- low level
    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> None:
        with self.lock:
            self.conn.executemany(sql, seq)
            self.conn.commit()

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self.lock:
            cur = self.conn.execute(sql, params)
            return cur.fetchall()

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        with self.lock:
            cur = self.conn.execute(sql, params)
            return cur.fetchone()

    def scalar(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = self.query_one(sql, params)
        if row is None:
            return default
        value = row[0]
        return default if value is None else value

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def close(self) -> None:
        with self.lock:
            try:
                self.conn.execute("PRAGMA optimize")
                self.conn.commit()
            except sqlite3.Error:
                pass
            self.conn.close()

