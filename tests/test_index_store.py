"""The offset cache that makes relaunches cheap."""
from __future__ import annotations

from pathlib import Path

from observer import index_store
from observer.index_store import IndexStore


def test_roundtrip(store):
    store.put("a.jsonl", 100, 5.0, 90, {"tokens": {"input": 7}, "_offset": 90})
    got = store.get("a.jsonl")
    assert got is not None
    size, mtime, offset, agg = got
    assert (size, mtime, offset) == (100, 5.0, 90)
    assert agg["tokens"]["input"] == 7


def test_put_is_an_upsert(store):
    store.put("a.jsonl", 10, 1.0, 10, {"n": 1})
    store.put("a.jsonl", 20, 2.0, 20, {"n": 2})
    assert store.indexed_count() == 1
    assert store.get("a.jsonl")[3]["n"] == 2


def test_missing_returns_none(store):
    assert store.get("nope.jsonl") is None


def test_forget_missing_prunes_deleted_transcripts(store):
    store.put("keep.jsonl", 1, 1.0, 1, {})
    store.put("gone.jsonl", 1, 1.0, 1, {})
    assert store.forget_missing({"keep.jsonl"}) == 1
    assert store.get("gone.jsonl") is None
    assert store.get("keep.jsonl") is not None


def test_schema_bump_discards_stale_aggregates(tmp_path: Path, monkeypatch):
    """The aggregate blob shape is owned by the parser, so a version change has
    to force a re-index rather than reuse an incompatible cache."""
    db = tmp_path / "index.db"
    first = IndexStore(db)
    first.put("a.jsonl", 1, 1.0, 1, {"old": True})
    first.close()

    monkeypatch.setattr(index_store, "SCHEMA_VERSION", index_store.SCHEMA_VERSION + 1)
    second = IndexStore(db)
    assert second.indexed_count() == 0
    second.close()


def test_corrupt_aggregate_is_treated_as_a_miss(store):
    store.put("a.jsonl", 1, 1.0, 1, {})
    with store._lock:
        store._conn.execute("UPDATE files SET agg='{not json' WHERE path='a.jsonl'")
        store._conn.commit()
    assert store.get("a.jsonl") is None
