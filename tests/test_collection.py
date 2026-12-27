"""Synthetic USB frames, disposable ledgers and an entirely local fake Pi download."""

import errno
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import chess
import pytest
from fastapi.testclient import TestClient

from dgtledger import backup, collection, transfer
from dgtledger.collection import bundle
from dgtledger.library import import_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.runtime import Runtime
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store, new_game
from dgtledger.trace_source import trace_source
from dgtledger.web import create_app


@pytest.fixture
def pair(tmp_path, monkeypatch):
    with (
        closing(Store(tmp_path / "Pi" / "board.db")) as pi,
        closing(Store(tmp_path / "Zoë # مكتبة" / "desktop.db")) as desk,
    ):

        def download(port, path):
            backup.snapshot(pi.path, path)
            with path.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()

        monkeypatch.setattr(transfer, "_download", download)
        yield pi, desk


def _record(pi):
    recorder = Recorder(pi)
    recorder.status("connected", "Synthetic", now=0)
    board = chess.Board()
    for i, san in enumerate((None, "e4", "c5")):
        if san:
            board.push_san(san)
        frame = bytes(".PRNBKQprnbkq".index(piece) for piece in cells_for(board)[::-1])
        recorder.feed(b"\x86\x00\x43" + frame, now=1 + 2 * i)
        recorder.tick(now=2.5 + 2 * i)
    return recorder


def test_combined_download_is_private_verified_and_releases_its_lock(pair, monkeypatch):
    pi, desk = pair
    rec = _record(pi)
    rec.finish(rec.game_id, "*", rec.game["revision"])
    name = transfer.pull(desk)["archive"]
    rt = Runtime(desk)
    headers = {"X-Ledger": "1", "X-DGT-Session": desk.run}
    with TestClient(create_app(rt), base_url="http://127.0.0.1:8765") as client:
        route = "/api/collection"
        assert client.post(route, json={}).status_code == 403
        assert client.get(route).status_code == 405
        with monkeypatch.context() as patch:
            patch.setattr(rt, "fixed_device", "simulated")
            assert client.post(route, headers=headers, json={}).status_code == 400

        def failing(*_):
            raise OSError(errno.ENOSPC, "storage fixture")

        with monkeypatch.context() as patch:
            patch.setattr(collection, "bundle", failing)
            assert client.post(route, headers=headers, json={}).status_code == 507
        result = client.post(route, headers=headers, json={})
        assert result.is_success and result.headers["content-type"] == "application/zip"
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["x-games"] == result.headers["x-archives"] == "1"
        digest = hashlib.sha256(result.content).hexdigest()
        assert result.headers["x-sha256"] == digest
        assert f"plykeep-{digest[:12]}.zip" in result.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(result.content)) as saved:
            assert saved.namelist() == ["ledger.sqlite3", "archives/" + name]
            assert (
                saved.read("archives/" + name)
                == (desk.path.parent / "archives" / name).read_bytes()
            )
        assert client.get("/api/snapshot", headers=headers).is_success
        assert not list(desk.path.parent.glob("dgt-export-*"))


def test_combined_cli_exclusive_publish_and_missing_source(pair, tmp_path):
    _, desk = pair
    target = tmp_path / "Saved #1.zip"
    missing = tmp_path / "absent.sqlite3"

    def run(path):
        return subprocess.run(
            [sys.executable, "-B", "-m", "dgtledger", "--db", path, "bundle", target],
            capture_output=True,
            check=False,
        )

    assert run(missing).returncode != 0 and not missing.exists() and not target.exists()
    import_pgn(desk, "1. d4 *")
    proc = run(desk.path)
    assert proc.returncode == 0, proc.stderr
    receipt = json.loads(proc.stdout)
    assert receipt["archives"] == 0 and receipt["games"] == 1
    assert run(desk.path).returncode != 0
    assert receipt["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    fresh = tmp_path / "restored"

    def recover(digest):
        return subprocess.run(
            [sys.executable, "-B", "-m", "dgtledger", "recover", target, fresh, "--sha256", digest],
            check=False,
            capture_output=True,
        )

    assert recover("a" * 64).returncode != 0 and not fresh.exists()
    restored = recover(receipt["sha256"])
    assert restored.returncode == 0, restored.stderr
    assert json.loads(restored.stdout) == receipt
    assert recover(receipt["sha256"]).returncode != 0
    assert backup.verify(fresh / "ledger.sqlite3")["games"] == 1


def test_restore_full_collection_and_replay_wireless_readings(pair, tmp_path):
    pi, desk = pair
    import_pgn(desk, "1. d4 *")
    rec = _record(pi)
    live = transfer.pull(desk)
    assert live["active"] == 1 and not live["ids"]
    raw_id = rec.finish(rec.game_id, "*", rec.game["revision"])
    completed = transfer.pull(desk)
    (local_id,) = completed["ids"]
    assert local_id != raw_id
    original_trace = sensor_trace(pi.path, raw_id)
    assert original_trace["readings"] == 3
    with pi.transaction():
        game = pi.get(raw_id)
        game["result"] = "1-0"
        pi.save(game)
    conflict = transfer.pull(desk)
    assert conflict["conflicts"] == 1 and not conflict["ids"]
    assert transfer.pull(desk)["archive"] == conflict["archive"]

    # A Pi file can survive even if its desktop import was interrupted before commit.
    folder = desk.path.parent / "archives"
    with pi.transaction():
        pi.set_setting("players", {"white": "New name"})
    extra = backup.snapshot(pi.path, tmp_path / "extra.db").read_bytes()
    orphan = "bridge-" + hashlib.sha256(extra).hexdigest() + ".sqlite3"
    (folder / orphan).write_bytes(extra)
    (folder / "personal.txt").write_text("Private unrelated file")
    names = {item["archive"] for item in (live, completed, conflict)} | {orphan}
    sources = {name: (folder / name).read_bytes() for name in names}
    assert len(names) == 4
    with desk.transaction():
        desk.set_setting("players", {"white": "Zoë"})
        desk.put_analysis(local_id, {"engine": "Desktop"})
        active = desk.insert(new_game(moves=["d2d4"]), live=True)
        desk.chunk(b"local USB", active["id"], 1.0)
    before = desk.db.total_changes
    target = tmp_path / "Fêtes #1.zip"
    summary = bundle(desk, target)
    assert desk.db.total_changes == before
    assert sources == {name: (folder / name).read_bytes() for name in names}

    # Rehearse standard ZIP extraction on this test's own output, into a fresh folder only.
    fresh = tmp_path / "fresh restore"
    fresh.mkdir(exist_ok=False)
    with zipfile.ZipFile(target) as saved:
        assert saved.testzip() is None
        assert saved.namelist() == ["ledger.sqlite3"] + [f"archives/{n}" for n in sorted(names)]
        assert all(i.compress_type == zipfile.ZIP_DEFLATED for i in saved.infolist())
        assert summary == {
            "games": 3,
            "archives": 4,
            "bytes": target.stat().st_size,
            "uncompressed_bytes": sum(i.file_size for i in saved.infolist()),
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        }
        saved.extractall(fresh)
    ledger = fresh / "ledger.sqlite3"
    assert backup.verify(ledger) == backup.verify(desk.path)
    assert transfer._inspect(ledger)[1] == 1
    for name in names:
        restored = fresh / "archives" / name
        assert restored.read_bytes() == sources[name]
        assert transfer._inspect(restored)[1] == int(name == live["archive"])
    with closing(Store(ledger)) as recovered:
        assert recovered.active() == active
        assert recovered.analysis(local_id) == {"engine": "Desktop"}
        assert recovered.setting("players") == {"white": "Zoë"}
        assert recovered.get(local_id)["result"] == "*"
        assert recovered.db.execute("SELECT raw FROM chunks").fetchone()[0] == b"local USB"
        source = trace_source(recovered, local_id)
        assert source == (fresh / "archives" / completed["archive"], raw_id)
        assert sensor_trace(*source) == original_trace


def test_committed_wal_only_and_zip64_streaming(pair, tmp_path, monkeypatch):
    _, desk = pair
    with desk.transaction():
        desk.insert(new_game(moves=["g1f3"]))
        desk.chunk(b"\x86" * 512_000, 1, 1.0)
    target = tmp_path / "desktop.zip"
    with desk.transaction(), monkeypatch.context() as changes:
        desk.insert(new_game(moves=["e2e3"]))  # Halfway through recording.
        changes.setattr(zipfile, "ZIP64_LIMIT", 64_000)
        changes.setattr(Path, "read_bytes", lambda *args: pytest.fail("Whole-file read"))
        summary = bundle(desk, target)
    assert summary["games"] == 1 and summary["archives"] == 0
    assert desk.counts()["games"] == 2
    with zipfile.ZipFile(target) as saved:
        assert saved.namelist() == ["ledger.sqlite3"]
        assert saved.infolist()[0].extract_version == 45
        assert saved.testzip() is None
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0


def test_read_only_relative_source_needs_no_writable_store(pair, tmp_path, monkeypatch):
    pi, desk = pair
    with pi.transaction():
        pi.insert(new_game(moves=["d2d4"]))
    transfer.pull(desk)
    source = backup.snapshot(desk.path, desk.path.with_name("read-only.sqlite3"))
    source.chmod(0o400)
    before = source.read_bytes()
    assert before[18:20] == b"\x01\x01"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Store, "__init__", lambda *args: pytest.fail("Writable Store opened"))
    relative = Path("Pi") / ".." / source.relative_to(tmp_path)
    summary = bundle(relative, Path("collection.zip"))
    assert summary["games"] == summary["archives"] == 1
    assert source.read_bytes() == before
    assert list(source.parent.glob(source.name + "*")) == [source]
    with pytest.raises(FileNotFoundError):
        bundle(Path("missing.db"), Path("unexpected.zip"))
    assert not Path("missing.db").exists() and not Path("unexpected.zip").exists()


def test_recording_and_pull_continue_during_compression(pair, tmp_path, monkeypatch):
    pi, desk = pair
    with pi.transaction():
        pi.insert(new_game(moves=["d2d4"]))
    earlier = transfer.pull(desk)
    entered, release = Event(), Event()
    write = zipfile.ZipFile.write

    def pause(self, source, *args, **kwargs):
        if source.name == "ledger.sqlite3":
            entered.set()
            assert release.wait(timeout=10)
        return write(self, source, *args, **kwargs)

    def update():
        with desk.transaction():
            desk.insert(new_game(moves=["b2b3"]), live=True)
        with pi.transaction():
            pi.insert(new_game(moves=["a2a4"]))
        return transfer.pull(desk)

    monkeypatch.setattr(zipfile.ZipFile, "write", pause)
    target = tmp_path / "point-in-time.zip"
    with ThreadPoolExecutor(max_workers=2) as pool:
        job = pool.submit(bundle, desk, target)
        try:
            assert entered.wait(timeout=5)
            assert pool.submit(update).result(timeout=5)["imported"] == 1
        finally:
            release.set()
        assert job.result(timeout=5)["games"] == 1
    with zipfile.ZipFile(target) as saved:
        assert saved.namelist() == ["ledger.sqlite3", f"archives/{earlier['archive']}"]
    assert desk.counts()["games"] == 3


def test_pending_download_is_never_collected(pair, tmp_path, monkeypatch):
    pi, desk = pair
    with pi.transaction():
        pi.insert(new_game(moves=["d2d4"]))
    download = transfer._download

    def during_download(port, path):
        digest = download(port, path)
        assert bundle(desk, tmp_path / "pending.zip")["archives"] == 0
        return digest

    monkeypatch.setattr(transfer, "_download", during_download)
    assert transfer.pull(desk)["imported"] == 1
    assert bundle(desk, tmp_path / "ready.zip")["archives"] == 1


@pytest.mark.parametrize("receipt", ["live", "conflict", "import", "missing", "malformed"])
def test_missing_or_invalid_references_never_publish(pair, tmp_path, receipt):
    _, desk = pair
    name = "bridge-" + "a" * 64 + ".sqlite3"
    with desk.transaction():
        if receipt in ("live", "conflict"):
            desk.event(
                "pull",
                archive=name,
                active=int(receipt == "live"),
                conflicts=int(receipt == "conflict"),
            )
        else:
            game = new_game("bridge", moves=["a2a4"])
            row = desk.insert(game, origin="bridge:" + game["uid"])
            if receipt != "missing":
                value = "../" + name if receipt == "malformed" else name
                desk.event("imported", row["id"], source="bridge", archive=value)
    target = tmp_path / "missing.zip"
    with pytest.raises(ValueError, match="Missing|Invalid"):
        bundle(desk, target)
    assert not target.exists() and not list(tmp_path.glob(".bundle-*"))


@pytest.mark.parametrize("change", ["wrong snapshot", "capture", "duplicate", "local edits"])
def test_game_identity_and_editable_metadata(pair, tmp_path, change):
    pi, desk = pair
    empty = transfer.pull(desk)["archive"]
    import_pgn(pi, "1. d4 d5 *")
    local = transfer.pull(desk)["ids"][0]
    with desk.transaction():
        if change == "wrong snapshot":
            # Both valid files are present. The receipt now points to the wrong one.
            desk.db.execute(
                "UPDATE events SET detail=json_set(detail,'$.archive',?) WHERE kind='imported'",
                (empty,),
            )
        elif change == "duplicate":
            desk.event("imported", local, plies=2)
        else:
            game = desk.get(local)
            if change == "capture":
                game["moves"] = ["e2e4", "c7c5"]
            else:
                game.update(white="Edited", notes="Endgame practice", result="1-0")
            desk.save(game)
    target = tmp_path / "score.zip"
    if change == "local edits":
        assert bundle(desk, target)["games"] == 1
    else:
        with pytest.raises(ValueError, match="match|ambiguous"):
            bundle(desk, target)
        assert not target.exists()


@pytest.mark.parametrize("suffix", ["-shm", "-wal", "-journal", ".unknown", ".sqlite3-wal2"])
def test_sidecars_are_rejected(pair, tmp_path, suffix):
    _, desk = pair
    path = desk.path.parent / "archives" / transfer.pull(desk)["archive"]
    sidecar = path.with_name(path.name + suffix)
    sidecar.write_bytes(b"untouched")
    target = tmp_path / "sidecar.zip"
    with pytest.raises(ValueError, match="sidecar"):
        bundle(desk, target)
    assert sidecar.read_bytes() == b"untouched" and not target.exists()


@pytest.mark.parametrize("issue", ["checksum", "schema", "wal", "hardlink", "directory"])
def test_bad_unreferenced_archive_never_publishes(pair, tmp_path, issue):
    pi, desk = pair
    source = backup.snapshot(pi.path, tmp_path / "source.db")
    if issue == "schema":
        with closing(sqlite3.connect(source)) as db:
            db.execute("PRAGMA application_id=1")
    if issue == "wal":
        source = pi.path
    data = source.read_bytes()
    digest = "a" * 64 if issue == "checksum" else hashlib.sha256(data).hexdigest()
    folder = desk.path.parent / "archives"
    folder.mkdir()
    archive = folder / f"bridge-{digest}.sqlite3"
    if issue == "hardlink":
        archive.hardlink_to(source)
    elif issue == "directory":
        archive.mkdir()
    else:
        archive.write_bytes(data)
    target = tmp_path / "invalid.zip"
    with pytest.raises(ValueError):
        bundle(desk, target)
    assert not target.exists() and not list(tmp_path.glob(".bundle-*"))


@pytest.mark.parametrize("location", ["archives", "destination", "source"])
def test_linked_folder_is_never_traversed(pair, tmp_path, location):
    _, desk = pair
    private = tmp_path / "other"
    (private / "child").mkdir(parents=True)
    link = desk.path.parent / "archives" if location == "archives" else tmp_path / "alias"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(private), str(link))
    else:
        link.symlink_to(private, target_is_directory=True)
    directory = link / "child" if location == "destination" else tmp_path
    source = link / "child" / "test.db" if location == "source" else desk
    with pytest.raises(ValueError, match="links"):
        bundle(source, directory / "test.zip")
    assert not list((private / "child").iterdir()) and not (tmp_path / "test.zip").exists()


def test_linked_snapshot_and_dangling_destination(pair, tmp_path):
    pi, desk = pair
    folder = desk.path.parent / "archives"
    folder.mkdir()
    original = backup.snapshot(pi.path, tmp_path / "outside.db")
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    link = folder / f"bridge-{digest}.sqlite3"
    target = tmp_path / "linked.zip"
    try:
        link.symlink_to(original)
        target.symlink_to(tmp_path / "other.zip")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows does not permit symbolic file links for this account")
        raise
    with pytest.raises(FileExistsError):
        bundle(desk, target)
    with pytest.raises(ValueError, match="links"):
        bundle(desk, tmp_path / "backup.zip")
    with pytest.raises(ValueError, match="links"):
        bundle(link, tmp_path / "linked-source.zip")
    assert target.is_symlink() and link.is_symlink() and not (tmp_path / "other.zip").exists()


def test_only_zip_files_outside_archive_directory(pair, tmp_path):
    _, desk = pair
    folder = desk.path.parent / "archives"
    folder.mkdir()
    for target in (folder / "collection.zip", tmp_path / "db-wal", tmp_path / "recording.db"):
        with pytest.raises(ValueError, match="zip"):
            bundle(desk, target)
        assert not target.exists()


@pytest.mark.parametrize("race", [False, True])
def test_no_replace_even_at_publication(pair, tmp_path, monkeypatch, race):
    _, desk = pair
    target = tmp_path / "existing.zip"
    publish = os.rename if os.name == "nt" else os.link

    def collide(source, dest, *args, **kwargs):
        if dest == target:
            target.write_bytes(b"keep")
        return publish(source, dest, *args, **kwargs)

    if race:
        monkeypatch.setattr(os, publish.__name__, collide)
    else:
        target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        bundle(desk, target)
    assert target.read_bytes() == b"keep" and not list(tmp_path.glob(".bundle-*"))


@pytest.mark.parametrize("issue", ["crc", "changed", "full"])
def test_detect_damage_before_publication(pair, tmp_path, monkeypatch, issue):
    _, desk = pair
    transfer.pull(desk)
    target = tmp_path / "broken.zip"
    write = zipfile.ZipFile.write

    def damage(self, source, name, *args, **kwargs):
        if name == "ledger.sqlite3":
            return write(self, source, name, *args, **kwargs)
        if issue == "full":
            raise OSError(errno.ENOSPC, "disk full")
        if issue == "changed":
            # Correct CRC, identical length, wrong content.
            return self.writestr(name, b"x" * source.stat().st_size)
        write(self, source, name, *args, **kwargs)
        self.filelist[-1].CRC ^= 1

    monkeypatch.setattr(zipfile.ZipFile, "write", damage)
    with pytest.raises(OSError if issue == "full" else ValueError, match="disk full|ZIP"):
        bundle(desk, target)
    assert not target.exists() and not list(tmp_path.glob(".bundle-*"))
