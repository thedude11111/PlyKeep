"""Verified local SQLite snapshots of all ledger data, including committed WAL pages.

Use local storage and trusted directories. The source connection is read-only and
participates in SQLite locking, so SQLite can maintain its usual WAL/SHM files.
Never open a live WAL database with immutable=1 or copy just its main file.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

_TABLES = ("games", "events", "chunks")
_SIDECARS = ("-journal", "-wal", "-shm")


def _paths(path: Path) -> Iterator[Path]:
    yield path
    for suffix in _SIDECARS:
        yield path.with_name(path.name + suffix)


@contextmanager
def _reader(path: Path) -> Iterator[sqlite3.Connection]:
    # Check before opening so a missing input never becomes an empty database.
    for item in _paths(path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            if item == path:
                raise
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Expected a regular database file, found {item}")
        # A second name for the main file does not also name its WAL. SQLite
        # can report a valid but stale checkpoint through such an alias.
        if info.st_nlink > 1:
            raise ValueError(f"Cannot safely read a hard-linked SQLite file: {item}")

    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")  # Pin all reads to the same transaction while writers continue in WAL.
        for table in _TABLES:
            entry = db.execute("SELECT type FROM sqlite_schema WHERE name=?", (table,)).fetchone()
            primary = [col[1] for col in db.execute(f"PRAGMA table_info({table})") if col[5]]
            if entry != ("table",) or primary != ["id"]:
                raise ValueError(f"Expected ledger table {table} with id as its primary key")
        yield db


def verify(source: Path) -> dict[str, str | int]:
    """Return consistent row counts and integrity status, raising on any failure."""
    with _reader(Path(source)) as db:
        check = db.execute("PRAGMA integrity_check").fetchone()
        if check != ("ok",):
            raise sqlite3.DatabaseError(f"SQLite integrity check failed: {check}")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.DatabaseError("SQLite foreign key check failed")
        counts = {
            name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in _TABLES
        }
        return {"integrity_check": "ok", **counts}


def _check_target(path: Path) -> None:
    if path.name.lower().endswith(_SIDECARS):
        raise ValueError("A backup cannot use a SQLite journal or WAL sidecar name")
    for item in _paths(path):
        # Includes dangling symlinks and stale sidecars that could compromise a restore.
        if os.path.lexists(item):
            raise FileExistsError(f"Refusing to replace existing path {item}")


def _copy(source: Path, staging: Path) -> None:
    # Connection.backup retries BUSY/LOCKED indefinitely by default.
    last_progress = time.monotonic()

    def progress(status: int, remaining: int, total: int) -> None:
        nonlocal last_progress
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            if time.monotonic() - last_progress >= 5:
                raise TimeoutError("SQLite remained busy during backup")
        else:
            last_progress = time.monotonic()

    staging.touch(mode=0o600, exist_ok=False)
    with _reader(source) as reader, closing(sqlite3.connect(staging)) as writer:
        reader.backup(writer, pages=256, progress=progress, sleep=0.05)
        # A WAL source can copy its journaling mode. Produce one portable,
        # checkpointed file whose verification needs no writable directory.
        if writer.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise sqlite3.DatabaseError("Could not finalize the backup as a single file")


def private_copy(source: Path, destination: Path) -> Path:
    """Build a verified copy in a caller-owned, unpublished scratch file.

    Android app storage can prohibit hard links. Only the caller knows the fresh
    random name and it must discard the file on failure. For user-visible paths
    use snapshot(), which provides atomic, no-replacement publication.
    """
    target = Path(destination)
    _check_target(target)
    _copy(Path(source), target)
    verify(target)
    with target.open("r+b") as file:
        os.fsync(file.fileno())
    return target


def snapshot(source: Path, destination: Path) -> Path:
    """Publish a consistent, verified snapshot at a new path in an existing folder.

    On Unix the local filesystem must support hard links. Publication fails
    closed if another process wins the destination name during the backup.
    """
    target = Path(destination)
    _check_target(target)
    with tempfile.TemporaryDirectory(prefix=".ledger-", dir=target.parent) as directory:
        staging = Path(directory) / "copy.db"
        private_copy(source, staging)
        _check_target(target)
        if os.name == "nt":
            os.rename(staging, target)  # Windows rename never replaces an existing target.
        else:
            os.link(staging, target)  # Unix rename would clobber another writer's file.
    if os.name == "posix":
        folder = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    return target


def restore(source: Path, destination: Path) -> Path:
    """Restore to a fresh database, retaining the source and any existing ledger."""
    return snapshot(source, destination)
