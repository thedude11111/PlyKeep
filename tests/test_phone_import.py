"""Disposable phone and desktop ledgers, synthetic DGT data and in-memory uploads."""

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import chess
import pytest
from fastapi.testclient import TestClient

from dgtledger import backup, collection, transfer
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.runtime import Runtime
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store, new_game
from dgtledger.trace_source import trace_source
from dgtledger.web import create_app


@pytest.fixture
def desktop(tmp_path):
    with closing(Store(tmp_path / "desktop" / "ledger.db")) as store:
        yield store


@pytest.fixture
def phone(tmp_path):
    with closing(Store(tmp_path / "phone" / "ledger.db")) as store:
        recorder = Recorder(store)
        recorder.status("connected", "Synthetic USB", now=0)
        board = chess.Board()
        for index, move in enumerate((None, "d4", "Nf6")):
            if move:
                board.push_san(move)
            frame = bytes(".PRNBKQprnbkq".index(piece) for piece in cells_for(board))
            recorder.feed(b"\x86\x00\x43" + frame, now=1 + index * 2)
            recorder.tick(now=2.5 + index * 2)
        ident = recorder.finish(recorder.game_id, "*", recorder.game["revision"])
        with store.transaction():
            store.insert(new_game("sample", moves=["e2e4"]))
            store.insert(new_game(moves=["c2c4"]), live=True)
        data = backup.snapshot(store.path, tmp_path / "send.db").read_bytes()
        return data, sensor_trace(store.path, ident)


def metadata(data):
    return {"size": len(data), "digest": hashlib.sha256(data).hexdigest()}


def test_phone_import_retains_original_readings_and_local_edits(desktop, phone, tmp_path):
    data, trace = phone
    with desktop.transaction():
        desktop.insert(new_game(moves=["a2a4"]))

    class Fragmented(io.BytesIO):
        def read(self, size):
            assert 0 < size <= 256 * 1024
            return super().read(min(size, 73))

    stream = Fragmented(b"header" + data + b"next")
    stream.seek(6)
    first = transfer.receive(desktop, stream, **metadata(data))
    assert stream.read(4) == b"next"
    assert first == {
        "archive": f"bridge-{hashlib.sha256(data).hexdigest()}.sqlite3",
        "imported": 1,
        "ids": [2],
        "skipped": 1,
        "active": 1,
        "conflicts": 0,
    }
    archive = desktop.path.parent / "archives" / first["archive"]
    assert archive.read_bytes() == data
    assert desktop.events(2)[0]["detail"]["original_source"] == "board"
    assert desktop.counts()["chunks"] == 0
    assert desktop.get(2)["moves"] == ["d2d4", "g8f6"]
    assert trace_source(desktop, 2) == (archive, 1)
    assert trace["readings"] == 3 and sensor_trace(archive, 1) == trace

    repeat = transfer.receive(desktop, io.BytesIO(data), **metadata(data))
    assert repeat["skipped"] == 2 and not repeat["ids"]
    with desktop.transaction():
        edited = desktop.get(2)
        edited["notes"] = "Keep this."
        desktop.save(edited)
    conflict = transfer.receive(desktop, io.BytesIO(data), **metadata(data))
    assert conflict["differences"] == [{"id": 2, "categories": ["notes and bookmarks"]}]
    assert desktop.get(2)["notes"] == "Keep this."
    assert list(archive.parent.iterdir()) == [archive]
    assert collection.bundle(desktop, tmp_path / "saved.zip")["archives"] == 1


def test_missing_phone_snapshot_guides_replay_and_backup_recovery(desktop, phone, tmp_path):
    data, trace = phone
    imported = transfer.receive(desktop, io.BytesIO(data), **metadata(data))
    ident = imported["ids"][0]
    archive = desktop.path.parent / "archives" / imported["archive"]
    saved = tmp_path / "original-phone.sqlite3"
    archive.rename(saved)
    with TestClient(create_app(Runtime(desktop)), base_url="http://localhost") as client:
        response = client.get(f"/api/games/{ident}/readings")
        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Restore the original recorder snapshot in the archives folder from your backup."
        )
    with pytest.raises(ValueError, match="Missing recorder snapshot. Restore bridge-"):
        collection.bundle(desktop, tmp_path / "incomplete.zip")
    assert not (tmp_path / "incomplete.zip").exists()
    saved.rename(archive)
    assert sensor_trace(*trace_source(desktop, ident)) == trace
    assert collection.bundle(desktop, tmp_path / "complete.zip")["archives"] == 1


def test_can_defer_after_usb_play_begins_during_upload(desktop, phone):
    data, _ = phone
    started, resume = Event(), Event()

    class Paused(io.BytesIO):
        def read(self, size):
            started.set()
            assert resume.wait(5)
            return super().read(size)

    stream = Paused(data)

    def check():
        assert stream.tell() == len(data)
        if desktop.active():
            raise ValueError("USB in use")

    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(transfer.receive, desktop, stream, before_merge=check, **metadata(data))
        try:
            assert started.wait(5)
            with desktop.transaction():
                desktop.insert(new_game(moves=["b2b4"]), live=True)
        finally:
            resume.set()
        with pytest.raises(ValueError, match="USB in use"):
            job.result(timeout=5)
    assert desktop.active()["moves"] == ["b2b4"]
    assert not desktop.events()
    assert not any((desktop.path.parent / "archives").iterdir())


@pytest.mark.parametrize(
    "bad",
    [
        {"size": 511},
        {"size": 2 * 1024**3 + 1},
        {"size": 512.0},
        {"size": "512"},
        {"digest": "A" * 64},
        {"digest": "f" * 63},
        {"digest": None},
        {"digest": "../backup"},
    ],
)
def test_invalid_metadata_rejected_before_reading(desktop, bad):
    stream = io.BytesIO(b"x" * 512)
    with pytest.raises(ValueError, match="SHA-256"):
        transfer.receive(desktop, stream, **({"size": 512, "digest": "f" * 64} | bad))
    assert stream.tell() == 0
    assert not desktop.events()


@pytest.mark.parametrize("damage", ["truncated", "error", "oversend", "checksum", "wal"])
def test_failed_upload_never_reaches_merge_guard_or_archive(desktop, phone, damage):
    data, _ = phone
    manifest = metadata(data)
    if damage == "wal":
        data = data[:18] + b"\x02\x02" + data[20:]
        manifest = metadata(data)
    elif damage == "checksum":
        data = data[:-1] + bytes([data[-1] ^ 1])
    elif damage == "truncated":
        data = data[:-1]

    class Upload(io.BytesIO):
        def read(self, size):
            if damage == "error":
                if self.tell():
                    raise ConnectionResetError("Disconnected")
                return super().read(100)
            if damage == "oversend":
                return b"x" * (size + 1)
            return super().read(size)

    with pytest.raises(ConnectionResetError if damage == "error" else ValueError):
        transfer.receive(desktop, Upload(data), before_merge=pytest.fail, **manifest)
    assert not desktop.listing() and not desktop.events()
    assert not any((desktop.path.parent / "archives").iterdir())
