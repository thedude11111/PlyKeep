"""Recovery drills for locally generated, disposable ZIPs. No device or network."""

import errno
import hashlib
import os
import shutil
import sqlite3
import stat
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import chess
import pytest

from dgtledger import backup, collection, transfer
from dgtledger.collection import bundle, recover
from dgtledger.library import import_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source


@pytest.fixture(scope="module")
def wireless(tmp_path_factory):
    home = tmp_path_factory.mktemp("wireless")
    source = home / "copy.zip"
    with (
        closing(Store(home / "pc" / "scores.db")) as desk,
        closing(Store(home / "pi" / "board.db")) as pi,
    ):

        def download(port, path):
            return hashlib.sha256(backup.snapshot(pi.path, path).read_bytes()).hexdigest()

        import_pgn(desk, "1. d4 *")
        rec = Recorder(pi)
        rec.status("connected", "Synthetic", now=0)
        board = chess.Board()
        for i in (0, 1):
            if i:
                board.push_san("e4")
            frame = bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board))
            rec.feed(b"\x86\x00\x43" + frame, now=1 + 2 * i)
            rec.tick(now=2.5 + 2 * i)
        with patch.object(transfer, "_download", download):
            active = transfer.pull(desk)["archive"]
            remote = rec.finish(rec.game_id, "*", rec.game["revision"])
            closed = transfer.pull(desk)
        with patch.object(zipfile, "ZIP64_LIMIT", 512):
            summary = bundle(desk, source)
        return SimpleNamespace(
            source=source,
            summary=summary,
            local=closed["ids"][0],
            remote=remote,
            active="archives/" + active,
            closed="archives/" + closed["archive"],
            trace=sensor_trace(pi.path, remote),
        )


def test_recover_zip64_read_only_pi_and_writable_desktop(wireless, tmp_path, monkeypatch):
    target = tmp_path / "Zoë # مكتبة" / ".data"
    target.parent.mkdir()
    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", lambda *a: pytest.fail("Whole-file read"))
        m.setattr(zipfile.ZipFile, "read", lambda *a: pytest.fail("Whole-member read"))
        result = recover(wireless.source, target, sha256=wireless.summary["sha256"].upper())
    assert result == wireless.summary
    assert result["archives"] == result["games"] == 2
    with zipfile.ZipFile(wireless.source) as saved:
        for info in saved.infolist():
            assert info.extract_version == 45
            output = target / info.filename
            assert output.read_bytes() == saved.read(info)
            assert bool(output.stat().st_mode & 0o222) == (info.filename == "ledger.sqlite3")
    ledger = target / "ledger.sqlite3"
    assert backup.verify(ledger)["games"] == 2
    with closing(Store(ledger)) as restored:
        origin = trace_source(restored, wireless.local)
        assert origin == (target / wireless.closed, wireless.remote)
        assert sensor_trace(*origin) == wireless.trace
        with restored.transaction():
            restored.set_setting("players", {"white": "After restore"})
    with closing(Store(ledger)) as reopened:
        assert reopened.setting("players") == {"white": "After restore"}
    assert hashlib.sha256(wireless.source.read_bytes()).hexdigest() == result["sha256"]


def test_standalone_ledger_without_digest_or_pi(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = Path("pc.zip")
    with closing(Store(tmp_path / "desktop.db")) as store:
        summary = bundle(store, source)
    assert recover(source, Path("fresh")) == summary
    assert list(Path("fresh").iterdir()) == [Path("fresh/ledger.sqlite3")]
    assert backup.verify(Path("fresh/ledger.sqlite3"))["games"] == 0


def _members(wireless):
    with zipfile.ZipFile(wireless.source) as saved:
        return {i.filename: saved.read(i) for i in saved.infolist()}


def _write(path, members):
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as out:
        for name, data in members.items():
            out.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return path


def _rejected(source, tmp_path, error=ValueError, **kwargs):
    target = tmp_path / "failed"
    with pytest.raises(error) as caught:
        recover(source, target, **kwargs)
    assert not target.exists() and not list(tmp_path.glob(".recover-*"))
    return caught.value


@pytest.mark.parametrize("digest", ["0" * 64, "g" * 64, "abc", "1" * 64 + "\n", 1])
def test_bad_digest_never_publishes(wireless, tmp_path, digest):
    assert "SHA-256" in str(_rejected(wireless.source, tmp_path, sha256=digest))


@pytest.mark.parametrize(
    "problem",
    [
        "missing ledger",
        "missing active",
        "missing original",
        "wrong hash",
        "stale receipt",
        "foreign schema",
        "wal",
        "crc",
        "truncated",
    ],
)
def test_structural_damage_and_stale_references(wireless, tmp_path, problem):
    members = _members(wireless)
    if problem.startswith("missing"):
        members.pop(
            {
                "missing ledger": "ledger.sqlite3",
                "missing active": wireless.active,
                "missing original": wireless.closed,
            }[problem]
        )
    elif problem == "wrong hash":
        members[wireless.closed] = members[wireless.active]
    elif problem in ("stale receipt", "foreign schema"):
        ledger = tmp_path / "mutated.db"
        ledger.write_bytes(members["ledger.sqlite3"])
        with closing(sqlite3.connect(ledger)) as db, db:
            if problem == "stale receipt":
                db.execute(
                    """UPDATE events SET detail=json_set(detail,'$.archive',?)
                       WHERE kind='imported' AND game_id=?""",
                    (Path(wireless.active).name, wireless.local),
                )
            else:
                db.execute("PRAGMA application_id=0")
        members["ledger.sqlite3"] = ledger.read_bytes()
    elif problem == "wal":
        raw = members["ledger.sqlite3"]
        members["ledger.sqlite3"] = raw[:18] + b"\x02\x02" + raw[20:]
    source = _write(tmp_path / "damaged.zip", members)
    if problem == "crc":
        with zipfile.ZipFile(source, "a") as saved:
            saved.infolist()[0].CRC ^= 1
            saved.comment = b"rewrite central directory"
    elif problem == "truncated":
        source.write_bytes(source.read_bytes()[:-32])
    _rejected(source, tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        "../escaped",
        "/absolute",
        "archives/../escaped",
        "C:/escaped",
        "ledger.sqlite3:alternate",
        "LEDGER.SQLITE3",
        "ledger.sqlite3-wal",
        "notes.txt",
        "archives/",
        "duplicate",
        "nul",
        "backslash",
        "link",
        "junction",
        "alternate name",
    ],
)
def test_member_allowlist_and_metadata(wireless, tmp_path, bad):
    members = _members(wireless)
    if bad in ("link", "junction", "alternate name"):
        info = zipfile.ZipInfo("ledger.sqlite3")
        if bad == "link":
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
        elif bad == "junction":
            info.external_attr = 0x400
        else:
            info.extra = b"\x0d\x00\x00\x00"
        members[info] = members.pop("ledger.sqlite3")
    elif bad == "nul":
        members["ledger.sqlite3_X"] = members.pop("ledger.sqlite3")
    elif bad not in ("duplicate", "backslash"):
        members[bad] = members["ledger.sqlite3"]
    source = _write(tmp_path / "unexpected.zip", members)
    if bad == "duplicate":
        with pytest.warns(UserWarning, match="Duplicate"), zipfile.ZipFile(source, "a") as saved:
            saved.writestr(
                "ledger.sqlite3", members["ledger.sqlite3"], compress_type=zipfile.ZIP_DEFLATED
            )
    elif bad == "backslash":
        source.write_bytes(source.read_bytes().replace(b"archives/", b"archives\\"))
    elif bad == "nul":
        source.write_bytes(source.read_bytes().replace(b"ledger.sqlite3_X", b"ledger.sqlite3\0X"))
    _rejected(source, tmp_path)
    assert not (tmp_path / "escaped").exists()


def test_insufficient_space_detected_before_reading_members(wireless, tmp_path, monkeypatch):
    free = wireless.summary["uncompressed_bytes"] - 1
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda *args: pytest.fail("Read too early"))
    assert _rejected(wireless.source, tmp_path, OSError).errno == errno.ENOSPC


def test_interrupted_restore_keeps_no_partial_tree(wireless, tmp_path, monkeypatch):
    copy = shutil.copyfileobj

    def full(reader, writer, length):
        if "bridge-" in str(writer.name):
            writer.write(reader.read(256))
            raise OSError(errno.ENOSPC, "Disk full")
        copy(reader, writer, length)

    monkeypatch.setattr(shutil, "copyfileobj", full)
    assert _rejected(wireless.source, tmp_path, OSError).errno == errno.ENOSPC


@pytest.mark.parametrize("location", ["source", "target"])
def test_never_follow_linked_folders(wireless, tmp_path, location):
    original = tmp_path / "original"
    original.mkdir()
    link = tmp_path / "alias"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(original), str(link))
    else:
        link.symlink_to(original, target_is_directory=True)
    if location == "source":
        shutil.copyfile(wireless.source, original / "copy.zip")
        _rejected(link / "copy.zip", tmp_path)
    else:
        _rejected(wireless.source, link)
        assert not list(original.iterdir())


def test_no_aliases_no_implicit_parents_and_no_existing_destinations(wireless, tmp_path):
    source = tmp_path / "source.zip"
    shutil.copyfile(wireless.source, source)
    for path in (source, tmp_path):
        with pytest.raises(FileExistsError):
            recover(source, path)
    existing = tmp_path / ".data"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        recover(source, existing)
    assert list(existing.iterdir()) == []
    with pytest.raises(FileNotFoundError):
        recover(source, tmp_path / "missing" / "child")
    assert not (tmp_path / "missing").exists()
    alias = tmp_path / "alias.zip"
    alias.hardlink_to(source)
    _rejected(alias, tmp_path)
    assert source.read_bytes() == wireless.source.read_bytes()


@pytest.mark.parametrize("suffix", ["\0hidden", ":alternate", ".", " "])
def test_destination_aliases_are_rejected(wireless, tmp_path, suffix):
    with pytest.raises(ValueError):
        recover(wireless.source, tmp_path / ("folder" + suffix))
    assert not list(tmp_path.iterdir())


def test_backup_alias_created_during_verification(wireless, tmp_path, monkeypatch):
    source = tmp_path / "source.zip"
    shutil.copyfile(wireless.source, source)
    validate = collection._validate_restore

    def alias(root):
        result = validate(root)
        (tmp_path / "alias.zip").hardlink_to(source)
        return result

    monkeypatch.setattr(collection, "_validate_restore", alias)
    assert "changed" in str(_rejected(source, tmp_path))


def test_empty_directory_appearing_at_publication_wins(wireless, tmp_path, monkeypatch):
    publish = collection._publish_folder

    def race(root, target):
        target.mkdir()
        publish(root, target)

    monkeypatch.setattr(collection, "_publish_folder", race)
    other = tmp_path / "owned"
    with pytest.raises(FileExistsError):
        recover(wireless.source, other)
    assert other.is_dir() and not list(other.iterdir())
    assert not list(tmp_path.glob(".recover-*"))


def test_only_one_racing_restore_wins(wireless, tmp_path, monkeypatch):
    publish = collection._publish_folder
    both_ready = Barrier(2, timeout=10)
    target = tmp_path / "scores"

    def race(root, dest):
        both_ready.wait()
        publish(root, dest)

    def run():
        try:
            return recover(wireless.source, target)
        except FileExistsError:
            return None

    monkeypatch.setattr(collection, "_publish_folder", race)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run) for _ in range(2)]
    results = [job.result() for job in jobs]
    assert results.count(wireless.summary) == results.count(None) == 1
    with closing(Store(target / "ledger.sqlite3")) as recovered:
        assert sensor_trace(*trace_source(recovered, wireless.local)) == wireless.trace
    assert not list(tmp_path.glob(".recover-*"))
