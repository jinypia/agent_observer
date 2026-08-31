"""Persistent index of parsed transcript files.

The point of this module: there are ~250 Claude Code transcripts totalling
~490 MB on this machine, and the largest single session is 57 MB. Re-parsing
that on every launch would make the app unusable, so each file's parse result
is cached keyed by (size, mtime) and only the bytes appended since the last
read are parsed again.

Schema is intentionally tiny -- one row per transcript file:

    path        absolute transcript path (primary key)
    size        file size at the time of the last parse
    mtime       file mtime at the time of the last parse
    offset      byte offset of the end of the last *complete* line consumed
    agg         JSON blob of the rolled-up aggregate (tokens, counts, meta)
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Iterator, Optional

SCHEMA_VERSION = 2

_DDL = """
CREATE TABLE IF NOT EXISTS files (
    path   TEXT PRIMARY KEY,
    size   INTEGER NOT NULL,
    mtime  REAL    NOT NULL,
    offset INTEGER NOT NULL,
    agg    TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""


class IndexStore:
    """Thread-safe-enough SQLite wrapper.

    A single connection guarded by a lock: the indexer thread writes, the UI
    thread never touches it directly.
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_DDL)
        self._migrate()

    def _migrate(self) -> None:
        cur = self._conn.execute("SELECT v FROM meta WHERE k='schema'")
        row = cur.fetchone()
        current = int(row[0]) if row else 0
        if current != SCHEMA_VERSION:
            # The aggregate blob shape is owned by the parser; on any version
            # change the cheapest correct move is a full re-index.
            self._conn.execute("DELETE FROM files")
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(k,v) VALUES('schema',?)",
                (str(SCHEMA_VERSION),),
            )
            self._conn.commit()

    def get(self, path: str) -> Optional[tuple[int, float, int, dict]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT size, mtime, offset, agg FROM files WHERE path=?", (path,)
            )
            row = cur.fetchone()
        if not row:
            return None
        try:
            agg = json.loads(row[3])
        except (ValueError, TypeError):
            return None
        return int(row[0]), float(row[1]), int(row[2]), agg

    def put(self, path: str, size: int, mtime: float, offset: int, agg: dict) -> None:
        blob = json.dumps(agg, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                "INSERT INTO files(path,size,mtime,offset,agg) VALUES(?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET size=?, mtime=?, offset=?, agg=?",
                (path, size, mtime, offset, blob, size, mtime, offset, blob),
            )
            self._conn.commit()

    def all_paths(self) -> Iterator[str]:
        with self._lock:
            rows = self._conn.execute("SELECT path FROM files").fetchall()
        for r in rows:
            yield r[0]

    def forget_missing(self, existing: set[str]) -> int:
        """Drop rows for transcripts that no longer exist on disk."""
        stale = [p for p in self.all_paths() if p not in existing]
        if stale:
            with self._lock:
                self._conn.executemany("DELETE FROM files WHERE path=?", [(p,) for p in stale])
                self._conn.commit()
        return len(stale)

    def indexed_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
