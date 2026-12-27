"""One local, unencrypted ZIP of the desktop ledger and its original Pi journals."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import zipfile
import zlib
from contextlib import closing
from pathlib import Path

from . import backup, transfer
from .store import APP_ID, SCHEMA, Store
from .trace_source import _ARCHIVE, _CAPTURE, _check_file, _unlinked

_Receipts = dict[str, list[int]]
_MISMATCH = (
    "A transferred game does not match its original recorder snapshot. Check the desktop ledger."
)


def _directory(path: Path) -> None:
    # Inspect ancestors from the root down, before opening any child of a junction.
    if os.name == "nt" and path.drive.startswith("\\\\"):
        raise ValueError("Choose a local folder for the backup.")
    for part in reversed((path, *path.parents)):
        try:
            info = _unlinked(part)
        except ValueError as exc:
            raise ValueError("Choose a local folder without links or junctions.") from exc
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Choose an existing local directory without links.")


def _schema(db: sqlite3.Connection) -> None:
    with closing(sqlite3.connect(":memory:")) as model:
        model.executescript(SCHEMA)
        if (
            db.execute("PRAGMA application_id").fetchone() != (APP_ID,)
            or db.execute("PRAGMA user_version").fetchone() != (1,)
            or db.execute("PRAGMA journal_mode").fetchone() != ("delete",)
            or transfer._layout(db) != transfer._layout(model)
        ):
            raise ValueError("Incompatible PlyKeep database or schema.")


def _receipts(ledger: Path) -> tuple[int, _Receipts]:
    with backup._reader(ledger) as db:
        _schema(db)
        games = db.execute("SELECT count(*) FROM games").fetchone()[0]
        if db.execute("""
            SELECT 1 FROM games g
             WHERE (origin LIKE 'bridge:%' OR json_extract(data,'$.source')='bridge')
               AND (SELECT count(*) != 1 OR
                           count(*) FILTER (WHERE json_extract(detail,'$.source')='bridge') != 1
                      FROM events WHERE game_id=g.id AND kind='imported')
             LIMIT 1
        """).fetchone():
            raise ValueError(
                "Missing or ambiguous wireless import record. Check the desktop ledger."
            )
        required: _Receipts = {}
        # Pull receipts also cover conflicts, repeats and active-only recordings.
        for kind, game_id, name in db.execute("""
            SELECT kind,game_id,json_extract(detail,'$.archive') FROM events
             WHERE kind='pull' OR (kind='imported' AND json_extract(detail,'$.source')='bridge')
        """):
            if not isinstance(name, str) or not _ARCHIVE.fullmatch(name):
                raise ValueError("Invalid recorder snapshot reference. Check the desktop ledger.")
            ids = required.setdefault(name, [])
            if kind == "imported":
                ids.append(game_id)
        return games, required


def _check_games(local: sqlite3.Connection, pi: sqlite3.Connection, ids: list[int]) -> None:
    # Match immutable capture fields just as sensor replay does. Desktop notes,
    # results and analysis can differ. Imported PGNs may also have come via the Pi.
    for game_id in ids:
        row = local.execute(
            "SELECT uid,data FROM games WHERE id=? AND live=0 AND origin='bridge:'||uid",
            (game_id,),
        ).fetchone()
        if row is None:
            raise ValueError(_MISMATCH)
        uid, data = row
        remote = pi.execute("SELECT data FROM games WHERE uid=? AND live=0", (uid,)).fetchone()
        if remote is None:
            raise ValueError(_MISMATCH)
        try:
            game, original = json.loads(data), json.loads(remote[0])
        except (ValueError, RecursionError, TypeError) as exc:
            raise ValueError(_MISMATCH) from exc
        if (
            not isinstance(game, dict)
            or not isinstance(original, dict)
            or game.get("source") != "bridge"
            or game.get("uid") != uid
            or original.get("uid") != uid
            or any(original.get(key) != game.get(key) for key in _CAPTURE)
        ):
            raise ValueError(_MISMATCH)


def _inventory(folder: Path, required: _Receipts) -> list[Path]:
    paths = []
    try:
        meta = _unlinked(folder)
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISDIR(meta.st_mode):
            raise ValueError("Expected a local archives folder.")
        for path in folder.iterdir():
            # Never recurse into in-progress .pull-* directories or collect personal files.
            if _ARCHIVE.fullmatch(path.name):
                paths.append(path)
            elif path.name.lower().startswith("bridge-") or path.name.lower().endswith(
                backup._SIDECARS
            ):
                raise ValueError(
                    "Unexpected recorder snapshot name or sidecar in the archives folder."
                )
    missing = required.keys() - {path.name for path in paths}
    if missing:
        raise ValueError(
            f"Missing recorder snapshot. Restore {min(missing)} in the archives folder."
        )
    return sorted(paths)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_archive(archive: Path, local: sqlite3.Connection, required: _Receipts) -> str:
    digest = _ARCHIVE.fullmatch(archive.name)[1]
    try:
        # A concurrent POSIX pull briefly owns both the staging and published links.
        if os.name == "posix" and archive.lstat().st_nlink > 1:
            transfer._same_archive(archive, digest)
        _check_file(archive, digest)
    except FileExistsError as exc:
        raise ValueError("Recorder snapshot checksum or link check failed.") from exc
    backup.verify(archive)
    with backup._reader(archive) as db:
        _schema(db)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, transfer._MAX_GAME_BYTES)
        _check_games(local, db, required.get(archive.name, []))
    return digest


def _write(
    path: Path, ledger: Path, archives: list[Path], required: _Receipts
) -> dict[str, tuple[int, str]]:
    members = {ledger.name: (ledger.stat().st_size, _digest(ledger))}
    path.touch(mode=0o600, exist_ok=False)
    with (
        backup._reader(ledger) as local,
        zipfile.ZipFile(
            path, "w", zipfile.ZIP_DEFLATED, allowZip64=True, strict_timestamps=False
        ) as out,
    ):
        out.write(ledger, ledger.name)
        for archive in archives:
            digest = _check_archive(archive, local, required)
            name = f"archives/{archive.name}"
            members[name] = (_unlinked(archive).st_size, digest)
            out.write(archive, name)
    return members


def _verify(path: Path, members: dict[str, tuple[int, str]]) -> None:
    with zipfile.ZipFile(path) as saved:
        if saved.namelist() != list(members):
            raise ValueError("Unexpected ZIP contents. Try the backup again.")
        for info in saved.infolist():
            size, expected = members[info.filename]
            if info.compress_type != zipfile.ZIP_DEFLATED or info.flag_bits & 1:
                raise ValueError("Unexpected ZIP encoding. Try the backup again.")
            with saved.open(info) as stream:
                # Reading to EOF also checks each member's CRC, without extracting any files.
                if (
                    info.file_size != size
                    or hashlib.file_digest(stream, "sha256").hexdigest() != expected
                ):
                    raise ValueError("ZIP checksum mismatch. Try the backup again.")


def _sync_directory(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def bundle(store: Store | Path, destination: Path) -> dict[str, int | str]:
    """Publish a new ZIP in a trusted local directory, without taking the recorder lock.

    Pull publishes each immutable Pi file before committing its desktop receipts.
    Pin the ledger first, then include every published snapshot visible at inventory
    time. A racing pull may contribute an extra file, never a dangling reference.
    """
    # CLI callers can supply a file directly, without opening a writable Store or
    # migrating an older journal. Resolve only checked directories, never a file link.
    source = store.path if isinstance(store, Store) else Path(store).absolute()
    _directory(source.parent)
    source = source.parent.resolve() / source.name
    _unlinked(source)
    folder = source.parent / "archives"
    target = Path(destination).absolute()
    _directory(target.parent)
    if os.path.lexists(target):
        raise FileExistsError("Choose a new backup name. This path already exists.")
    if (
        target.suffix.lower() != ".zip"
        or ":" in target.name
        or target.parent.resolve().is_relative_to(folder)
    ):
        raise ValueError("Choose a new .zip file outside the archives folder.")
    with tempfile.TemporaryDirectory(prefix=".bundle-", dir=target.parent) as directory:
        staging = Path(directory) / "backup.zip"
        try:
            ledger = backup.snapshot(source, Path(directory) / "ledger.sqlite3")
            games, required = _receipts(ledger)
            archives = _inventory(folder, required)
            members = _write(staging, ledger, archives, required)
            with staging.open("r+b") as stream:
                os.fsync(stream.fileno())
            _verify(staging, members)
        except sqlite3.Error as exc:
            raise ValueError(
                "A ledger failed SQLite verification. Check the original files."
            ) from exc
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, zlib.error) as exc:
            raise ValueError("ZIP verification failed. Try the backup again.") from exc
        summary = {
            "archives": len(archives),
            "games": games,
            "bytes": staging.stat().st_size,
            "uncompressed_bytes": sum(size for size, _ in members.values()),
            "sha256": _digest(staging),
        }
        # Both publication operations fail if another writer has claimed this name.
        _directory(target.parent)
        if os.name == "nt":
            os.rename(staging, target)
        else:
            os.link(staging, target)
    _sync_directory(target.parent)
    return summary


def _unpack(saved: zipfile.ZipFile, root: Path) -> int:
    names = set()
    total = 0
    for info in saved.infolist():
        name = info.orig_filename  # Before zipfile truncates NULs or normalizes separators.
        archive = name.startswith("archives/") and _ARCHIVE.fullmatch(
            name.removeprefix("archives/")
        )
        # Only the Zip64 size/offset field is emitted by bundle. In particular,
        # reject alternate Unicode names and link metadata from other ZIP tools.
        extra = info.extra
        if extra and not (
            extra[:2] == b"\x01\x00"
            and len(extra) in (12, 20, 28)
            and int.from_bytes(extra[2:4], "little") == len(extra) - 4
        ):
            raise ValueError("Unexpected ZIP metadata. Use the original backup.")
        if (
            name != info.filename
            or name in names
            or (name != "ledger.sqlite3" and not archive)
            or info.compress_type != zipfile.ZIP_DEFLATED
            or info.flag_bits not in (0, 0x800)
            or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
            or info.external_attr & 0x458  # DOS volume label, directory, device or reparse point
            or info.file_size < 512
            or (archive and info.file_size > transfer._MAX_BYTES)
        ):
            raise ValueError("Unexpected ZIP member. Use the original backup.")
        names.add(name)
        total += info.file_size
    if "ledger.sqlite3" not in names:
        raise ValueError("The backup is missing ledger.sqlite3.")
    if total > shutil.disk_usage(root.parent).free:
        raise OSError(errno.ENOSPC, f"Restoring this backup needs {total:,} free bytes.")
    root.mkdir(mode=0o700)
    if len(names) > 1:
        (root / "archives").mkdir(mode=0o700)
    for info in saved.infolist():
        path = root / info.filename
        with saved.open(info) as reader, path.open("xb") as writer:
            # Reading to EOF verifies the original CRC. Never inherit archived permissions.
            shutil.copyfileobj(reader, writer, length=256 * 1024)
            if writer.tell() != info.file_size:
                raise ValueError("Incomplete ZIP member. Use the original backup.")
            writer.flush()
            path.chmod(0o600 if info.filename == "ledger.sqlite3" else stat.S_IREAD)
            os.fsync(writer.fileno())
    return total


def _validate_restore(root: Path) -> tuple[int, int]:
    ledger = root / "ledger.sqlite3"
    with ledger.open("rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\0" or header[18:20] != b"\x01\x01":
        raise ValueError("Expected a standalone ledger in the backup.")
    backup.verify(ledger)
    games, required = _receipts(ledger)
    archives = _inventory(root / "archives", required)
    with backup._reader(ledger) as local:
        for archive in archives:
            _check_archive(archive, local, required)
            if archive.stat().st_mode & 0o222:
                raise OSError("Choose a filesystem that preserves read-only recorder snapshots.")
    if archives:
        _sync_directory(root / "archives")
    _sync_directory(root)
    return games, len(archives)


def _publish_folder(root: Path, target: Path) -> None:
    _directory(target.parent)
    if os.name == "nt":
        os.rename(root, target)  # Fails if the target has appeared.
        return
    # POSIX rename can replace a racing empty directory. Never use it as a fallback.
    import ctypes

    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if sys.platform != "linux" or rename is None:
        raise OSError(errno.ENOTSUP, "Safe recovery requires Windows or Linux with renameat2.")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    at_fdcwd, no_replace = -100, 1
    if rename(at_fdcwd, os.fsencode(root), at_fdcwd, os.fsencode(target), no_replace):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)


def recover(source: Path, destination: Path, *, sha256: str | None = None) -> dict[str, int | str]:
    """Check a trusted local bundle and publish the whole restore to a new folder."""
    source, target = Path(source).absolute(), Path(destination).absolute()
    _directory(source.parent)
    _directory(target.parent)
    source = source.parent.resolve() / source.name
    target = target.parent.resolve() / target.name
    if os.path.lexists(target):
        raise FileExistsError("Choose a new restore folder. This path already exists.")
    # ctypes would otherwise accept a destination truncated at an embedded NUL.
    if any(
        "\0" in name or ":" in name or name.endswith((" ", "."))
        for name in (source.name, target.name)
    ):
        raise ValueError("Choose a local backup file and a fresh folder without aliases.")
    before = _unlinked(source)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("Choose a regular backup file without links.")
    if sha256 is not None and (
        not isinstance(sha256, str) or not re.fullmatch("[0-9a-fA-F]{64}", sha256)
    ):
        raise ValueError("Expected the 64 hexadecimal digits of the backup SHA-256.")
    with (
        source.open("rb", buffering=0) as raw,
        tempfile.TemporaryDirectory(prefix=".recover-", dir=target.parent) as tmp,
    ):
        if not os.path.samestat(before, os.fstat(raw.fileno())):
            raise ValueError("Backup file changed before recovery.")
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
        if sha256 is not None and digest != sha256.lower():
            raise ValueError("Backup SHA-256 mismatch. Check the original file.")
        raw.seek(0)
        root = Path(tmp) / "collection"
        try:
            with zipfile.ZipFile(raw) as saved:
                total = _unpack(saved, root)
            games, count = _validate_restore(root)
        except sqlite3.Error as exc:
            raise ValueError("Backup failed SQLite verification.") from exc
        except (
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            EOFError,
            zlib.error,
            NotImplementedError,
        ) as exc:
            raise ValueError("ZIP verification failed. Check the original file.") from exc
        # A copy can overwrite the same inode, retain its size and restore its
        # timestamp. Recheck the bytes too, before publishing a recovered ledger
        # under a checksum that may describe the previous file contents. The
        # unbuffered handle ensures this reads the file again, not cached ZIP data.
        raw.seek(0)
        final_digest = hashlib.file_digest(raw, "sha256").hexdigest()
        after = _unlinked(source)
        if (
            final_digest != digest
            or not os.path.samestat(before, after)
            or after.st_nlink != 1
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size
        ):
            raise ValueError("Backup file changed during recovery.")
        _publish_folder(root, target)
    _sync_directory(target.parent)
    return {
        "games": games,
        "archives": count,
        "bytes": before.st_size,
        "uncompressed_bytes": total,
        "sha256": digest,
    }
