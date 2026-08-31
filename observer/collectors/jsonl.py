"""Shared machinery for append-only JSONL session logs.

Claude Code and Codex both record a session as a JSONL file that only ever grows,
which means both can be read the same way: remember the byte offset of the last
complete line, fold only the appended bytes into a running aggregate, and cache
that aggregate keyed by (size, mtime).

That read loop is the most delicate code in this project -- getting the offset
wrong double-counts tokens on every poll, and consuming a partial trailing line
corrupts an aggregate that is then cached. It lives here once, so the two
collectors cannot drift apart.

A subclass supplies three things: ``blank_agg()``, ``fold()`` and
``build_record()``.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from ..models import AgentRecord

# Read at most this many bytes per file per poll, so one very large append
# cannot stall the UI. The remainder is picked up on the next poll.
MAX_CHUNK_BYTES = 32 * 1024 * 1024

# Keep this many recent events per session in memory for the timeline panel.
MAX_EVENTS = 60

# A session that looks mid-turn but has not been touched in this long is
# treated as stalled rather than actively working.
STALL_SECONDS = 180.0


def parse_ts(value) -> Optional[float]:
    """ISO-8601 (with a trailing Z) -> epoch seconds."""
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def hour_key(ts: Optional[float]) -> Optional[str]:
    """Epoch seconds -> ``YYYY-MM-DDTHH`` in UTC."""
    if not ts:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H")


def read_new_lines(path: Path, offset: int,
                   max_bytes: int = MAX_CHUNK_BYTES) -> tuple[list[dict], int, int]:
    """Read complete JSON lines starting at ``offset``.

    Returns (objects, new_offset, bad_line_count). A partial trailing line --
    the writer was caught mid-append -- is left unconsumed so the next poll
    sees it whole.
    """
    objs: list[dict] = []
    bad = 0
    with open(path, "rb") as fh:
        fh.seek(offset)
        chunk = fh.read(max_bytes)
    if not chunk:
        return objs, offset, bad

    last_nl = chunk.rfind(b"\n")
    if last_nl == -1:
        return objs, offset, bad          # nothing complete yet
    usable = chunk[: last_nl + 1]
    for raw in usable.split(b"\n"):
        if not raw.strip():
            continue
        try:
            objs.append(json.loads(raw.decode("utf-8", "replace")))
        except ValueError:
            bad += 1
    return objs, offset + len(usable), bad


class SessionFile:
    """One discovered session log, with the stat data from its directory entry.

    ``os.scandir`` hands back size and mtime without an extra system call on
    Windows, so carrying them here means a poll does not have to stat each file
    again -- which was costing ~600 stat calls per poll across both sources.
    """

    __slots__ = ("path", "key", "size", "mtime")

    def __init__(self, path: Path, key: str, size: int, mtime: float):
        self.path = path
        self.key = key
        self.size = size
        self.mtime = mtime


class IncrementalJsonlCollector:
    """Base class for the transcript-backed collectors."""

    kind = "jsonl"
    skip_dir_names: tuple[str, ...] = ()

    # How long a directory listing stays usable. Re-walking a few hundred files
    # every poll is pure overhead; a new session showing up a few seconds late
    # costs nothing.
    listing_ttl = 15.0

    # A file touched this recently might still be growing, so its size and mtime
    # are re-read on every poll regardless of the listing cache. Older files are
    # finished transcripts whose size changes only if the session is resumed --
    # which the next walk picks up.
    hot_window = 3600.0

    def __init__(self, store, root: Path):
        self.store = store
        self.root = Path(root)
        self._events: dict[str, list] = {}     # path -> recent events
        self._aggs: dict[str, dict] = {}       # path -> live aggregate
        self._records: dict[str, AgentRecord] = {}   # path -> memoised record
        self._listing: Optional[list] = None
        self._listing_ts = 0.0
        self.revision = 0                      # bumped whenever an aggregate changes
        self.last_error: Optional[str] = None

    # -- subclass contract -------------------------------------------------
    def blank_agg(self) -> dict:
        raise NotImplementedError

    def fold(self, agg: dict, obj: dict, events: Optional[list]) -> None:
        raise NotImplementedError

    def build_record(self, path: Path, agg: dict) -> AgentRecord:
        raise NotImplementedError

    # -- discovery ---------------------------------------------------------
    def _walk(self) -> list[SessionFile]:
        """Enumerate session logs, taking size/mtime from the directory entry."""
        out: list[SessionFile] = []
        stack = [str(self.root)]
        while stack:
            base = stack.pop()
            try:
                with os.scandir(base) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if entry.name not in self.skip_dir_names:
                                    stack.append(entry.path)
                                continue
                            if not entry.name.endswith(".jsonl"):
                                continue
                            st = entry.stat()      # free on Windows: from the entry
                            out.append(
                                SessionFile(Path(entry.path), entry.path,
                                            st.st_size, st.st_mtime))
                        except OSError:
                            continue
            except OSError as exc:
                self.last_error = str(exc)
        # Newest first: the active sessions are the ones the user cares about.
        out.sort(key=lambda sf: sf.mtime, reverse=True)
        return out

    def list_sessions(self, force: bool = False) -> list[SessionFile]:
        """Cached directory listing, refreshed at most every ``listing_ttl``.

        The *walk* is cached; the stat data of recently touched files is not.
        That distinction matters more than it looks: ``refresh()`` decides
        whether to re-read a log by comparing ``sf.size`` against the offset it
        has already consumed, so handing it a stale size does not merely delay a
        listing -- it makes a live agent's appended bytes invisible, freezing its
        state for as long as the cache holds.
        """
        if not self.root.is_dir():
            self._listing, self._listing_ts = [], time.time()
            return []
        now = time.time()
        if (not force and self._listing is not None
                and now - self._listing_ts < self.listing_ttl):
            self._restat_hot(self._listing, now)
            return self._listing
        self._listing = self._walk()
        self._listing_ts = now
        return self._listing

    def _restat_hot(self, listing: list[SessionFile], now: float) -> None:
        """Re-read size/mtime for the few files that might still be growing.

        Statting every file cost ~99 ms per poll with a few hundred transcripts
        on a redirected home directory, which is what the listing cache was
        introduced to avoid. Statting only those touched within ``hot_window``
        costs a few milliseconds, because a live session keeps its own mtime
        current and so stays in this set for exactly as long as it stays live.
        """
        window = self.hot_window
        for sf in listing:
            # A file that was already cold at walk time cannot be recognised as
            # hot without statting it, so resuming a long-idle session is picked
            # up by the next walk instead. That bound is ``listing_ttl``.
            if now - sf.mtime > window:
                continue
            try:
                st = sf.path.stat()
            except OSError:
                continue                       # deleted or locked; refresh() copes
            sf.size = st.st_size
            sf.mtime = st.st_mtime

    def transcript_files(self) -> list[Path]:
        """Paths only -- kept for callers that do not need the stat data."""
        return [sf.path for sf in self.list_sessions()]

    # -- parsing -----------------------------------------------------------
    def _as_session_file(self, target) -> Optional[SessionFile]:
        if isinstance(target, SessionFile):
            return target
        path = Path(target)
        try:
            st = path.stat()
        except OSError:
            return None
        return SessionFile(path, str(path), st.st_size, st.st_mtime)

    def refresh(self, sf: SessionFile) -> tuple[Optional[dict], bool]:
        """Bring one session's aggregate up to date.

        Returns (aggregate, changed). The consumed byte offset is carried inside
        the aggregate (``_offset``) so the in-memory and SQLite-restored paths
        cannot disagree about how much of the file has already been folded in.
        """
        key = sf.key
        agg = self._aggs.get(key)
        had_cache_row = True

        if agg is None:
            cached = self.store.get(key)
            had_cache_row = cached is not None
            if cached:
                _c_size, _c_mtime, c_offset, c_agg = cached
                c_agg.setdefault("_offset", c_offset)
                agg = c_agg
            else:
                agg = self.blank_agg()
                agg["_offset"] = 0

        offset = int(agg.get("_offset") or 0)

        # Shorter than what we already consumed => rotated or truncated, so the
        # aggregate no longer describes this file. Start over.
        if sf.size < offset:
            agg = self.blank_agg()
            agg["_offset"] = offset = 0
        elif sf.size == offset and sf.mtime <= float(agg.get("_mtime") or 0.0):
            agg["_size"] = sf.size
            self._aggs[key] = agg
            return agg, False                     # untouched since last parse

        events = self._events.setdefault(key, [])
        objs, new_offset, _bad = read_new_lines(sf.path, offset)
        for obj in objs:
            self.fold(agg, obj, events)
        if len(events) > MAX_EVENTS:
            del events[: len(events) - MAX_EVENTS]

        # mtime is the most reliable "last touched" signal: entries can be
        # appended with no usable timestamp of their own.
        agg["_offset"] = new_offset
        agg["_mtime"] = sf.mtime
        agg["_size"] = sf.size
        self._aggs[key] = agg
        if objs:
            self.revision += 1
        if objs or not had_cache_row:
            self.store.put(key, sf.size, sf.mtime, new_offset, agg)
        return agg, bool(objs)

    def refresh_file(self, path) -> Optional[dict]:
        """Aggregate for one session, by path. Convenience for tests/scripts."""
        sf = self._as_session_file(path)
        if sf is None:
            return None
        return self.refresh(sf)[0]

    # -- public API --------------------------------------------------------
    @staticmethod
    def _is_settled(rec: AgentRecord) -> bool:
        """True once no passage of time can change this record's verdict.

        Every time-based transition in the state machines fires within
        ``STALL_SECONDS``; past that, an untouched session's derived state is
        fixed, so its record can be reused instead of rebuilt each poll.
        """
        return rec.idle_seconds > STALL_SECONDS

    def refresh_record(self, target) -> Optional[AgentRecord]:
        """Refresh one session and return its record, or None if unreadable.

        An unchanged, settled session returns a copy of the memoised record.
        Rebuilding all of them on every poll was the single largest cost in a steady
        state where a few hundred sessions are history and two are live.
        """
        sf = self._as_session_file(target)
        if sf is None:
            return None
        try:
            agg, changed = self.refresh(sf)
        except (OSError, ValueError) as exc:
            self.last_error = f"{sf.path.name}: {exc}"
            return None
        if agg is None:
            return None

        cached = self._records.get(sf.key)
        if cached is not None and not changed and self._is_settled(cached):
            # A shallow copy: the registry mutates pid/state/resources on the
            # record it is handed, and those must not accumulate on the template.
            return cached.clone()

        rec = self.build_record(sf.path, agg)
        self._records[sf.key] = rec
        return rec.clone()

    def scan(self, files: Optional[Iterable] = None) -> list[AgentRecord]:
        recs: list[AgentRecord] = []
        todo = list(files) if files is not None else self.list_sessions()
        for target in todo:
            rec = self.refresh_record(target)
            if rec is not None:
                recs.append(rec)
        return recs

    def events_for(self, source_path: str) -> list:
        return list(self._events.get(source_path) or [])

    def aggregate_for(self, source_path: str) -> dict:
        return self._aggs.get(source_path) or {}

    def aggregates(self) -> dict[str, dict]:
        """Every aggregate folded in so far, keyed by session path."""
        return self._aggs
