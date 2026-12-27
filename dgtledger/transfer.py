"""Import a trusted recorder snapshot from an SSH tunnel or a caller-provided stream.

Archive the exact snapshot before touching the desktop ledger. The digest checks
transfer integrity. The transport must authenticate and protect the source.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

from . import backup
from .notation import MAX_PLIES, export_pgn
from .store import APP_ID, SCHEMA, Store

_MAX_BYTES = 2 * 1024**3
_MAX_GAME_BYTES = 64 * 1024**2
_MAX_GAMES = 10_000
_MAX_PLIES = 500_000
_TEXT_FIELDS = ("white", "black", "event", "date", "round", "site", "notes", "result", "start_fen")


def _copy_snapshot(
    path: Path, read: Callable[[int], bytes], size: int, expected: str, deadline: float
) -> str:
    if (
        type(size) is not int
        or not 512 <= size <= _MAX_BYTES
        or not isinstance(expected, str)
        or not re.fullmatch("[0-9a-f]{64}", expected)
    ):
        raise ValueError("Expected a raw ledger snapshot with SHA-256 and size up to 2 GiB.")
    digest = hashlib.sha256()
    remaining = size
    path.touch(mode=0o600, exist_ok=False)
    with path.open("wb") as output:
        while remaining:
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out downloading the ledger snapshot.")
            limit = min(256 * 1024, remaining)
            data = read(limit)
            if not isinstance(data, bytes) or not data or len(data) > limit:
                raise ValueError("Incomplete ledger snapshot. Reconnect and try again.")
            output.write(data)
            digest.update(data)
            remaining -= len(data)
        if digest.hexdigest() != expected:
            raise ValueError("Snapshot checksum mismatch. Reconnect and try again.")
        output.flush()
        os.fsync(output.fileno())
    return expected


def _download(port: int, path: Path) -> str:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Expected an SSH tunnel port from 1 to 65535.")
    deadline = time.monotonic() + 1200
    # Direct connection only. Never consult a proxy or follow a redirect.
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=60)) as client:
        try:
            client.request("GET", "/api/snapshot", headers={"X-Ledger": "1"})
            response = client.getresponse()
        except OSError as exc:
            raise OSError(f"Check the recorder and the SSH tunnel on port {port}.") from exc
        with response:
            if response.status == 507:
                raise ValueError(
                    "The recorder needs free space for a temporary copy of its database. "
                    "Check storage on the Pi before retrying."
                )
            if response.status == 409:
                raise ValueError("The recorder is preparing another backup. Try again shortly.")
            if response.status != 200:
                raise ValueError(f"Recorder returned HTTP {response.status}.")
            size = response.getheader("Content-Length", "")
            expected = response.getheader("X-SHA256", "").lower()
            if (
                response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                != "application/octet-stream"
                or response.getheader("Transfer-Encoding") is not None
                or response.getheader("Content-Encoding", "identity") != "identity"
                or not re.fullmatch("[1-9][0-9]{0,9}", size)
            ):
                raise ValueError(
                    "Expected a raw ledger snapshot with SHA-256 and size up to 2 GiB."
                )
            return _copy_snapshot(path, response.read1, int(size), expected, deadline)


def _validate_game(uid: str, text: str) -> dict:
    game = json.loads(text)
    if (
        not isinstance(game, dict)
        or not isinstance(uid, str)
        or not 1 <= len(uid) <= 128
        or not uid.isprintable()
        or game.get("uid") != uid
        or type(game.get("revision")) is not int
        or not 0 <= game["revision"] < 2**63 - 1
        or not isinstance(game.get("moves"), list)
        or not (0 if game.get("draft") else 1) <= len(game["moves"]) <= MAX_PLIES
        or not all(isinstance(move, str) for move in game["moves"])
        or not isinstance(game.get("flags"), list)
        or not all(isinstance(flag, str) for flag in game["flags"])
        or not isinstance(game.get("times"), list)
        or len(game["times"]) not in (0, len(game["moves"]))
        or not all(isinstance(item, dict) for item in game["times"])
        or not all(isinstance(game.get(key), str) for key in _TEXT_FIELDS)
    ):
        raise ValueError("Invalid game fields")
    # Confirm the entire line, initial position, headers and result before publication.
    json.dumps(game, allow_nan=False, ensure_ascii=False).encode("utf-8")
    if game.get("draft"):
        from .drafts import choices_for
        from .recorder import board_for

        try:
            if game.get("result") != "*" or "reported_result" not in game["draft"]:
                raise ValueError("Invalid recovery draft result")
            for choice in choices_for(board_for(game), game["draft"]):
                export_pgn({**game, "moves": choice["line"]})
        except (AttributeError, KeyError, IndexError, TypeError) as exc:
            raise ValueError("Invalid recovery draft") from exc
    else:
        export_pgn(game)
    return game


def _layout(db: sqlite3.Connection) -> tuple:
    # Some v1 recorders predate the optional RX boundary marker. Compare the
    # event columns directly so ALTER TABLE and fresh installations agree.
    objects = db.execute("""
        SELECT type, name, tbl_name,
            CASE WHEN name='events' AND type='table' THEN NULL ELSE sql END
        FROM sqlite_schema ORDER BY type,name LIMIT 100
    """).fetchall()
    columns = [
        row[1:]
        for row in db.execute("PRAGMA table_xinfo(events)")
        if row[1:] != ("rx_boundary", "INTEGER", 0, None, 0, 0)
    ]
    return objects, columns


def _inspect(path: Path, *, near_limits: list[str] | None = None) -> tuple[list[str], int]:
    # A standalone backup uses rollback-journal format, never a missing WAL.
    with path.open("rb") as file:
        header = file.read(20)
        if header[:16] != b"SQLite format 3\0" or header[18:20] != b"\x01\x01":
            raise ValueError("Expected a standalone SQLite backup.")
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with (
        closing(sqlite3.connect(uri, uri=True)) as db,
        closing(sqlite3.connect(":memory:")) as model,
    ):
        db.execute("PRAGMA trusted_schema=OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_GAME_BYTES)
        model.executescript(SCHEMA)
        if (
            db.execute("PRAGMA application_id").fetchone() != (APP_ID,)
            or db.execute("PRAGMA user_version").fetchone() != (1,)
            or _layout(db) != _layout(model)
        ):
            raise ValueError("Incompatible PlyKeep database or schema.")
        counts = backup.verify(path)
        if counts["games"] > _MAX_GAMES:
            raise ValueError("Too many games for a single desktop import.")
        bad, active, size = db.execute("""
            SELECT COUNT(*) FILTER (WHERE live NOT IN (0,1) OR typeof(data)!='text'),
                   COUNT(*) FILTER (WHERE live=1), SUM(length(CAST(data AS BLOB))) FROM games
        """).fetchone()
        if bad or active > 1 or (size or 0) > _MAX_GAME_BYTES:
            raise ValueError("Invalid or oversized game table.")
        # Retain bounded serialized records. Network and PGN work happens outside
        # the capture lock. The only operation left under lock is a local merge.
        rows = []
        plies = 0
        for ident, uid, data in db.execute(
            "SELECT id,uid,data FROM games WHERE live=0 ORDER BY id"
        ):
            try:
                game = _validate_game(uid, data)
            except (ValueError, TypeError, RecursionError, OverflowError) as exc:
                raise ValueError(f"Invalid closed game at recorder row {ident}.") from exc
            plies += len(game["moves"])
            if plies > _MAX_PLIES:
                raise ValueError("Too many moves for a single desktop import.")
            rows.append(data)
        if near_limits is not None:
            # A pull validates the whole Pi history, including games already on
            # the desktop. Reuse these totals rather than scanning it again.
            for label, used, limit in (
                ("snapshot size", path.stat().st_size, _MAX_BYTES),
                ("games", counts["games"], _MAX_GAMES),
                ("game data", size or 0, _MAX_GAME_BYTES),
                ("half-moves in closed games", plies, _MAX_PLIES),
            ):
                if used * 4 >= limit * 3:
                    near_limits.append(f"{label} {used * 100 // limit}%")
    return rows, active


def _same_archive(target: Path, digest: str) -> None:
    # On Windows a racing rename can expose the new name just before its
    # exclusive handle is released. Recheck the path and digest on each try.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16, None):
        try:
            meta = target.lstat()
            if meta.st_nlink > 1 and os.name == "posix" and delay is not None:
                # A concurrent POSIX publisher may still hold its staging link.
                time.sleep(delay)
                continue
            if not stat.S_ISREG(meta.st_mode) or meta.st_size > _MAX_BYTES or meta.st_nlink > 1:
                raise FileExistsError("Archive path is already in use.")
            with target.open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                    raise FileExistsError("Existing snapshot has different contents.")
            return
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)


def _publish(staging: Path, target: Path, digest: str) -> None:
    for suffix in ("-journal", "-shm", "-wal"):
        if os.path.lexists(str(target) + suffix):
            raise FileExistsError("An archive sidecar already exists.")
    staging.chmod(stat.S_IREAD)
    try:
        if os.name == "nt":
            os.rename(staging, target)  # Windows refuses replacement.
        else:
            os.link(staging, target)  # Never use a replacing rename on POSIX.
    except (FileExistsError, PermissionError) as exc:
        # Byte-identical repeat pulls share one archive. Leave any other file alone.
        if isinstance(exc, PermissionError) and not (os.name == "nt" and target.exists()):
            raise
        _same_archive(target, digest)
    if os.name == "posix":
        # Also persist the archives/ entry when this was the first pull.
        for directory in (target.parent, target.parent.parent):
            folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)


_LOCAL_FIELDS = {"id", "live", "analysed", "source", "revision"}
_DIFFERENCES = (
    ("moves", {"start_fen", "moves", "draft"}),
    ("result", {"result"}),
    ("game details", {"white", "black", "event", "date", "round", "site"}),
    ("notes and bookmarks", {"notes", "annotations"}),
)


def _differences(desktop: dict, remote: dict) -> list[str]:
    """Describe content differences without reporting private values or guessing who edited."""
    missing = object()
    changed = {
        key
        for key in (desktop.keys() | remote.keys()) - _LOCAL_FIELDS
        if desktop.get(key, missing) != remote.get(key, missing)
    }
    categories = []
    for label, fields in _DIFFERENCES:
        if changed & fields:
            categories.append(label)
            changed.difference_update(fields)
    if changed:
        categories.append("other saved data")
    return categories


def pull(store: Store, port: int = 8766) -> dict:
    """Pull a trusted recorder over an operator-established loopback SSH tunnel."""
    try:
        return _import_snapshot(store, lambda path: _download(port, path), "Pi")
    except http.client.HTTPException as exc:
        raise ValueError("Invalid response from recorder. Check the SSH tunnel.") from exc


def receive(
    store: Store,
    stream: BinaryIO,
    *,
    size: int,
    digest: str,
    before_merge: Callable[[], None] | None = None,
) -> dict:
    """Receive exactly size bytes from a trusted file or authenticated phone upload.

    The caller owns the stream, sets socket timeouts and supplies the lowercase
    SHA-256. Never read past this body. The optional guard may raise ValueError
    to defer a verified upload before publishing any archive or desktop changes.
    """

    def stage(path: Path) -> str:
        return _copy_snapshot(path, stream.read, size, digest, time.monotonic() + 1200)

    return _import_snapshot(store, stage, "Android", before_merge)


def _import_snapshot(
    store: Store,
    stage: Callable[[Path], str],
    recorder: str,
    before_merge: Callable[[], None] | None = None,
) -> dict:
    """Archive a full verified snapshot and merge closed games without replacement.

    The archive is read-only to prevent accidental edits. It includes active games,
    raw USB logs, settings and events. Only closed games enter the desktop library.
    Identical UIDs with differing content are counted as conflicts and left intact.
    """
    folder = store.path.parent / "archives"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.resolve() != folder:
        raise ValueError("Select a local archive directory without links.")
    with tempfile.TemporaryDirectory(prefix=".pull-", dir=folder) as directory:
        staging = Path(directory) / "snapshot.sqlite3"
        near_limits = []
        try:
            digest = stage(staging)
            rows, active = _inspect(staging, near_limits=near_limits)
        except sqlite3.Error as exc:
            raise ValueError("Snapshot failed SQLite verification.") from exc
        archive = folder / f"bridge-{digest}.sqlite3"
        if before_merge is not None:
            before_merge()
        _publish(staging, archive, digest)

    ids = []
    differences = []
    skipped = 0
    with store.transaction():
        for data in rows:
            game = json.loads(data)
            # A demo is still in the complete snapshot. Relabelling it
            # as a board game would mix it into the user's real scores.
            if game.get("source") == "sample":
                skipped += 1
                continue
            uid = game["uid"]
            existing = store.db.execute(
                "SELECT id,live,data FROM games WHERE uid=?", (uid,)
            ).fetchone()
            if existing is not None:
                categories = (
                    ["live on this PC"]
                    if existing["live"]
                    else _differences(json.loads(existing["data"]), game)
                )
                if categories:
                    differences.append({"id": existing["id"], "categories": categories})
                else:
                    skipped += 1
                continue
            original_source = game.get("source")
            game["source"] = "bridge"
            imported = store.insert(game, origin=f"bridge:{uid}")
            ids.append(imported["id"])
            store.event(
                "imported",
                imported["id"],
                source="bridge",
                archive=archive.name,
                original_source=original_source,
            )
        result = {
            "archive": archive.name,
            "imported": len(ids),
            "skipped": skipped,
            "conflicts": len(differences),
            "active": active,
            "ids": ids,
        }
        if near_limits:
            result["capacity_warning"] = (
                f"{recorder} transfer limit warning ({', '.join(near_limits)}). "
                f"Back up both devices and plan a fresh {recorder} ledger."
            )
        store.event("pull", **{key: value for key, value in result.items() if key != "ids"})
    # A list of local links is useful in the receipt. Avoid repeating it in every event.
    if differences:
        result["differences"] = differences
    return result
