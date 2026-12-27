"""Local disposable databases only. No recorder, engine, or network required."""

import errno
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from dgtledger import backup


def _append(db: sqlite3.Connection, value: int) -> None:
    db.execute("INSERT INTO games VALUES (?, ?)", (value, f"Game {value}"))
    db.execute("INSERT INTO events VALUES (?, ?)", (value, value))
    db.execute("INSERT INTO chunks VALUES (?, ?, ?)", (value, value, bytes([0x86, 0, value])))


@pytest.fixture
def live(tmp_path):
    source = tmp_path / "résumé #1 100%.db"
    with closing(sqlite3.connect(source)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE games(id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE events(id INTEGER PRIMARY KEY, game INTEGER REFERENCES games(id));
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, game INTEGER REFERENCES games(id), raw BLOB);
            CREATE TABLE extras(id TEXT PRIMARY KEY, notes TEXT);
            INSERT INTO extras VALUES ('a', 'keep me');
        """)
        with db:
            _append(db, 1)
        yield source, db


def test_portable_wal_snapshot_and_restore(live, tmp_path):
    source, writer = live
    before = source.read_bytes()
    _append(writer, 2)  # Halfway through an uncommitted capture.
    target = tmp_path / "snapshot.db"
    assert backup.snapshot(source, target) == target
    assert source.read_bytes() == before
    writer.commit()
    assert backup.verify(source)["games"] == 2
    assert backup.verify(target) == {"integrity_check": "ok", "games": 1, "events": 1, "chunks": 1}
    assert list(tmp_path.glob("snapshot.db-*")) == []

    restored = tmp_path / "restored.db"
    assert backup.restore(target, restored) == restored
    assert backup.verify(restored) == backup.verify(target)
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute("SELECT * FROM chunks").fetchall() == [(1, 1, bytes([0x86, 0, 1]))]
        assert db.execute("SELECT * FROM extras").fetchall() == [("a", "keep me")]
        with db:
            _append(db, 2)
    assert backup.verify(restored)["events"] == 2
    assert backup.verify(target)["events"] == 1


def test_commit_during_multipage_backup(live, tmp_path, monkeypatch):
    source, writer = live
    with writer:
        writer.execute("INSERT INTO extras VALUES ('large', zeroblob(3145728))")

    # Force a real commit in a separate connection between two SQLite page batches.
    in_progress = threading.Event()
    committed = threading.Event()
    connect = sqlite3.connect

    class PausableReader(sqlite3.Connection):
        def backup(self, destination, *, progress=None, **kwargs):
            def pause(status, remaining, total):
                if remaining and not in_progress.is_set():
                    in_progress.set()
                    assert committed.wait(5)
                if progress:
                    progress(status, remaining, total)

            return super().backup(destination, progress=pause, **kwargs)

    def open_db(*args, **kwargs):
        return connect(*args, factory=PausableReader, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", open_db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(backup.snapshot, source, tmp_path / "concurrent.db")
        assert in_progress.wait(5)
        try:
            with writer:
                _append(writer, 2)
        finally:
            committed.set()
        copied = result.result(timeout=5)
    assert backup.verify(copied) == {"integrity_check": "ok", "games": 1, "events": 1, "chunks": 1}
    assert backup.verify(source)["chunks"] == 2


def test_only_one_concurrent_publisher_wins(live, tmp_path):
    source, _ = live
    target = tmp_path / "archive.db"
    barrier = threading.Barrier(2, timeout=5)

    def run():
        barrier.wait()
        try:
            return backup.snapshot(source, target)
        except FileExistsError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(run) for _ in range(2)]
    assert {f.result() for f in results} == {None, target}
    assert backup.verify(target) == backup.verify(source)
    assert not list(tmp_path.glob(".ledger-*"))


@pytest.mark.parametrize("suffix", ["", "-shm", "-wal", "-journal"])
def test_existing_database_or_orphaned_sidecar_is_never_replaced(live, tmp_path, suffix):
    source, _ = live
    target = tmp_path / "existing.db"
    reserved = Path(str(target) + suffix)
    reserved.write_bytes(b"preserve")
    with pytest.raises(FileExistsError):
        backup.restore(source, target)
    assert reserved.read_bytes() == b"preserve"
    if suffix:
        assert not target.exists()


def test_same_path_hard_link_or_reserved_wal_name(live, tmp_path):
    source, writer = live
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    with writer:
        _append(writer, 2)
    alias = tmp_path / "alias.db"
    os.link(source, alias)
    for path in (source, alias):
        with pytest.raises(FileExistsError):
            backup.snapshot(source, path)
        # The alias points to the checkpoint but has no WAL with game 2.
        with pytest.raises(ValueError, match="hard-linked"):
            backup.snapshot(path, tmp_path / "stale.db")
    with pytest.raises(ValueError):
        backup.snapshot(source, tmp_path / "future.db-wal")
    assert source.samefile(alias)
    assert writer.execute("SELECT count(*) FROM games").fetchone() == (2,)


def test_racer_appearing_at_publication_is_preserved(live, tmp_path, monkeypatch):
    source, _ = live
    target = tmp_path / "race.db"
    publish = os.rename if os.name == "nt" else os.link

    def race(staged, destination, *args, **kwargs):
        target.write_bytes(b"arrived first")
        return publish(staged, destination, *args, **kwargs)

    monkeypatch.setattr(os, publish.__name__, race)
    with pytest.raises(FileExistsError):
        backup.snapshot(source, target)
    assert target.read_bytes() == b"arrived first"
    assert not list(tmp_path.glob(".ledger-*"))


def test_symlinks_are_never_followed_or_replaced(live, tmp_path):
    source, _ = live
    dangling = tmp_path / "dangling"
    alias = tmp_path / "alias"
    try:
        dangling.symlink_to(tmp_path / "missing")
        alias.symlink_to(source)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Creating Windows symlinks requires developer mode or a privilege")
        raise
    for path in (alias, dangling):
        with pytest.raises(FileExistsError):
            backup.restore(source, path)
        with pytest.raises(ValueError):
            backup.verify(path)
        assert path.is_symlink()
    assert not (tmp_path / "missing").exists()


def test_missing_source_never_created(tmp_path):
    source = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        backup.verify(source)
    with pytest.raises(FileNotFoundError):
        backup.restore(source, tmp_path / "restored.db")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "change",
    [
        "DROP TABLE events",
        "DROP TABLE chunks; CREATE TABLE chunks(id INTEGER, data BLOB)",
        "DROP TABLE chunks; CREATE VIEW chunks AS SELECT * FROM events",
        "PRAGMA foreign_keys=OFF; INSERT INTO events VALUES (2, 999)",
    ],
)
def test_invalid_ledger_never_published(live, tmp_path, change):
    source, writer = live
    writer.executescript(change)
    target = tmp_path / "restored.db"
    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        backup.restore(source, target)
    assert not target.exists()
    assert not list(tmp_path.glob(".ledger-*"))


def test_corrupt_header(tmp_path):
    source = tmp_path / "corrupt.db"
    source.write_bytes(b"not a database" * 50)
    target = tmp_path / "restored.db"
    with pytest.raises(sqlite3.DatabaseError):
        backup.restore(source, target)
    assert not target.exists()


@pytest.mark.parametrize("reason", [KeyboardInterrupt(), OSError(errno.ENOSPC, "disk full")])
def test_interrupted_write_leaves_no_partial_target(live, tmp_path, monkeypatch, reason):
    source, _ = live
    target = tmp_path / "archive.db"
    before = set(tmp_path.iterdir())

    def fail(*args):
        raise reason

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(type(reason)):
        backup.snapshot(source, target)
    assert set(tmp_path.iterdir()) == before
    assert backup.verify(source)["chunks"] == 1
