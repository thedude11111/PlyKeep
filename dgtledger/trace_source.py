"""Locate the original sensor journal for a saved game, without changing either ledger."""

import json
import os
import re
import sqlite3
import stat
from pathlib import Path

from . import backup, transfer
from .store import APP_ID, Store

_ARCHIVE = re.compile(r"bridge-([0-9a-f]{64})\.sqlite3")
_PHYSICAL = "Sensor history is available only on original USB recordings."
_MISSING = "Restore the original recorder snapshot in the archives folder from your backup."
_MISMATCH = "This snapshot does not match the recorded game. " + _MISSING
# Names, result, event details, personal notes and the desktop revision can change.
_CAPTURE = ("start_fen", "moves", "rotated", "draft", "started", "ended", "times", "termination")


def _archive_digest(store: Store, game_id: int) -> str:
    # Use this game's one import receipt. Later pulls can contain conflicting scores.
    rows = store.db.execute(
        "SELECT detail FROM events WHERE game_id=? AND kind='imported' LIMIT 2", (game_id,)
    ).fetchall()
    detail = json.loads(rows[0][0]) if len(rows) == 1 else None
    if isinstance(detail, dict) and detail.get("source") == "bridge":
        name = detail.get("archive")
        if isinstance(name, str) and (match := _ARCHIVE.fullmatch(name)):
            return match[1]
    raise ValueError("Missing or ambiguous import record. Restore the original desktop ledger.")


def _unlinked(path: Path) -> os.stat_result:
    meta = path.lstat()
    if stat.S_ISLNK(meta.st_mode) or (
        os.name == "nt" and meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("Use an archives folder and snapshot without links.")
    return meta


def _check_file(path: Path, digest: str) -> None:
    # Check the directory before touching the child of a possible junction.
    if not stat.S_ISDIR(_unlinked(path.parent).st_mode) or path.parent.resolve() != path.parent:
        raise ValueError("Use a local archives directory without links.")
    meta = _unlinked(path)
    if meta.st_nlink != 1:
        raise ValueError("Use an archive file without hard links.")
    if not stat.S_ISREG(meta.st_mode) or not 512 <= meta.st_size <= transfer._MAX_BYTES:
        raise ValueError("Invalid recorder snapshot size or type. " + _MISSING)
    if any(os.path.lexists(item) for item in backup._paths(path) if item != path):
        raise ValueError("Expected a standalone snapshot with no SQLite sidecars. " + _MISSING)
    # The pull already validated the full archive. Recheck the exact bytes without
    # parsing every other game or running the ledger schema migration.
    transfer._same_archive(path, digest)
    with path.open("rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\0" or header[18:20] != b"\x01\x01":
        raise ValueError("Expected a standalone SQLite backup. " + _MISSING)
    after = _unlinked(path)
    if not os.path.samestat(meta, after) or meta.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("The recorder snapshot changed during verification. Try again.")


def _remote_id(path: Path, game: dict) -> int:
    with backup._reader(path) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, transfer._MAX_GAME_BYTES)
        if (
            db.execute("PRAGMA application_id").fetchone() != (APP_ID,)
            or db.execute("PRAGMA user_version").fetchone() != (1,)
            or db.execute("PRAGMA journal_mode").fetchone() != ("delete",)
        ):
            raise ValueError("Incompatible recorder snapshot. " + _MISSING)
        rows = db.execute(
            "SELECT id,live,origin,data FROM games WHERE uid=? LIMIT 2", (game["uid"],)
        ).fetchall()
    if len(rows) != 1:
        raise ValueError(_MISMATCH)
    raw_id, live, origin, data = rows[0]
    if raw_id <= 0 or live != 0:
        raise ValueError(_MISMATCH)
    try:
        original = transfer._validate_game(game["uid"], data)
    except (ValueError, TypeError, OverflowError, LookupError, RecursionError) as exc:
        raise ValueError("Invalid game in the recorder snapshot. " + _MISSING) from exc
    if original.get("source") != "board" or origin is not None:
        raise ValueError(_PHYSICAL)
    if any(original.get(key) != game.get(key) for key in _CAPTURE):
        raise ValueError(_MISMATCH)
    return raw_id


def trace_source(store: Store, game_id: int) -> tuple[Path, int]:
    """Return the verified local journal and its own game ID, including saved drafts."""
    if type(game_id) is not int or not 0 < game_id < 2**63:
        raise ValueError("Choose a saved game.")
    try:
        with store.lock:
            row = store.db.execute(
                "SELECT uid,live,origin,data FROM games WHERE id=?", (game_id,)
            ).fetchone()
            if row is None or row["live"] != 0:
                raise ValueError("Choose a finished game to review sensor history.")
            game = json.loads(row["data"])
            if not isinstance(game, dict) or game.get("uid") != row["uid"]:
                raise ValueError("Game identity mismatch. Check the original ledger.")
            if game.get("source") == "board" and row["origin"] is None:
                return store.path, game_id
            if game.get("source") != "bridge" or row["origin"] != "bridge:" + row["uid"]:
                raise ValueError(_PHYSICAL)
            digest = _archive_digest(store, game_id)
        # Reading the archive can take time. Never hold the recorder lock here.
        path = store.path.parent / "archives" / f"bridge-{digest}.sqlite3"
        _check_file(path, digest)
        return path, _remote_id(path, game)
    except FileNotFoundError as exc:
        raise ValueError(_MISSING) from exc
    except (OSError, sqlite3.Error, json.JSONDecodeError, RecursionError, TypeError) as exc:
        raise ValueError("Cannot verify the sensor recording. " + _MISSING) from exc
