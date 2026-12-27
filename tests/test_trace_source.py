"""Resolve synthetic USB games and local Pi snapshots, with no real devices or network."""

import hashlib
import json
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import chess
import pytest
from fastapi.testclient import TestClient

from dgtledger import backup, transfer
from dgtledger.library import edit_game, import_pgn
from dgtledger.notes import save_note
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game
from dgtledger.trace_source import trace_source
from dgtledger.web import create_app


@pytest.fixture
def pair(tmp_path, monkeypatch):
    with (
        closing(Store(tmp_path / "Pi" / "recorder.sqlite3")) as pi,
        closing(Store(tmp_path / "Zoë # مكتبة" / "desktop.sqlite3")) as desktop,
    ):

        def download(port, dest):
            backup.snapshot(pi.path, dest)
            return hashlib.sha256(dest.read_bytes()).hexdigest()

        monkeypatch.setattr(transfer, "_download", download)
        yield pi, desktop


def record(store, *, draft=False):
    r = Recorder(store)
    r.status("connected", "Synthetic", now=0)
    board = chess.Board()
    for idx, moves in enumerate([[], ["e4", "c5"]] if draft else [[], ["e4"], ["c5"]]):
        for move in moves:
            board.push_san(move)
        frame = bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board)[::-1])
        r.feed(b"\x86\x00\x43" + frame, now=1 + 2 * idx)
        r.tick(now=2.5 + 2 * idx)
    revision = r.game["revision"] if r.game else 0
    return r.finish(r.game_id, "*", revision, draft_key=r.draft_key())


def pulled(pair):
    pi, desk = pair
    raw_id = record(pi)
    result = transfer.pull(desk)
    archive = desk.path.parent / "archives" / result["archive"]
    return archive, raw_id, result["ids"][0]


def receipt(desk, name, **extra):
    with desk.transaction():
        g = new_game("bridge", moves=["e2e4"])
        item = desk.insert(g, origin=f"bridge:{g['uid']}")
        if name is not None:
            desk.event("imported", item["id"], source="bridge", archive=name, **extra)
    return item["id"]


@pytest.mark.parametrize("draft", [False, True])
def test_replay_only_original_game_after_edits_and_later_pulls(pair, draft):
    pi, desk = pair
    import_pgn(desk, "1. e4 c5 *")
    record(pi, draft=draft)
    raw_id = record(pi, draft=draft)  # Same moves as the first game, different identity.
    assert trace_source(pi, raw_id) == (pi.path, raw_id)
    first = transfer.pull(desk)
    target = first["ids"][1]
    assert target != raw_id and desk.get(target)["uid"] == pi.get(raw_id)["uid"]
    if draft:
        assert desk.get(target)["draft"] and desk.get(target)["moves"] == []
    else:
        revision = edit_game(
            Runtime(desk),
            target,
            desk.get(target)["revision"],
            {"notes": "Private", "result": "1-0", "white": "Edited", "date": "2025.01.01"},
        )
        save_note(desk, target, revision, 1, "Try a queen pawn instead", True)
    record(pi)
    assert transfer.pull(desk)["archive"] != first["archive"]
    folder = desk.path.parent / "archives"
    archive = folder / first["archive"]
    before = [(p, p.stat().st_mtime_ns) for p in sorted(folder.iterdir())]
    changes = desk.db.total_changes
    assert trace_source(desk, target) == (archive, raw_id)
    assert desk.db.total_changes == changes
    assert [(p, p.stat().st_mtime_ns) for p in sorted(folder.iterdir())] == before
    assert len(before) == 2


@pytest.mark.parametrize("draft", [True, False])
def test_readings_follow_the_original_pi_snapshot_without_merging_raw_bytes(pair, draft):
    pi, desk = pair
    remote = record(pi, draft=draft)
    import_pgn(pi, "1. e4 e5 *")
    import_pgn(desk, "1. c4 *")
    with TestClient(
        create_app(Runtime(desk)), base_url="http://localhost", headers={"X-Ledger": "1"}
    ) as client:
        result = client.post("/api/pull", json={}).json()
        board_id, pgn_id = result["ids"]
        assert board_id != remote
        url = f"/api/games/{board_id}"
        assert client.get(url).json()["has_readings"]
        before = desk.db.total_changes
        data = client.get(url + "/readings").json()
        assert data["id"] == board_id and data["source"] == "bridge" and data["rotated"]
        assert data["steps"][-1]["kind"] == "finished"
        assert data["steps"][0]["cells"].startswith("rnbqkbnr")
        assert data["readings"] == (2 if draft else 3)
        for i in [1, pgn_id]:
            assert not client.get(f"/api/games/{i}").json()["has_readings"]
            assert client.get(f"/api/games/{i}/readings").status_code == 400
        assert desk.db.total_changes == before and desk.counts()["chunks"] == 0
        assert client.get("/static/readings.js").is_success
        assert client.get("/static/trace_source.py").status_code == 404


def test_reject_unrelated_and_open_scores(pair):
    pi, desk = pair
    import_pgn(pi, "1. e4 *")
    imported = transfer.pull(desk)["ids"][0]
    with pytest.raises(ValueError, match="original USB"):
        trace_source(desk, imported)  # The remote row was itself a PGN import.
    with desk.transaction():
        invalid = [desk.insert(new_game(kind))["id"] for kind in ("sample", "import", "correction")]
        invalid.append(desk.insert(new_game(), live=True)["id"])
    for ident in [*invalid, None, True, 0, -1, 999, 2**63]:
        with pytest.raises(ValueError):
            trace_source(desk, ident)


def test_no_fallback_to_a_newer_snapshot(pair):
    pi, desk = pair
    archive, _, target = pulled(pair)
    restored = desk.path.parent / "another" / "restored.db"
    restored.parent.mkdir(exist_ok=True)
    backup.snapshot(desk.path, restored)
    with closing(Store(restored)) as other:
        record(pi)
        assert transfer.pull(other)["archive"] != archive.name
        with pytest.raises(ValueError, match="Restore the original recorder snapshot"):
            trace_source(other, target)


def test_newer_receipts_still_use_archived_source(pair):
    pi, desk = pair
    original = record(pi)
    import_pgn(pi, "1. d4 *")
    result = transfer.pull(desk)
    one, two = result["ids"]
    with desk.transaction():
        desk.db.execute(
            """UPDATE events SET detail=json_set(detail,'$.original_source','board')
               WHERE kind='imported'"""
        )
    assert trace_source(desk, one)[1] == original
    with pytest.raises(ValueError, match="original USB"):
        trace_source(desk, two)


@pytest.mark.parametrize(
    "filename",
    [
        None,
        "/",
        "../bridge-" + "a" * 64 + ".sqlite3",
        r"C:\test.sqlite3",
        "../other.db",
        "bridge-" + "a" * 64 + ".sqlite3:extra",
        "bridge-" + "a" * 64 + ".sqlite3\n",
        "bridge-" + "x" * 64 + ".sqlite3",
        "bridge-" + "0" * 65 + ".sqlite3",
    ],
)
def test_archive_name_comes_only_from_a_valid_import_event(pair, filename):
    _, desk = pair
    with pytest.raises(ValueError, match="import record"):
        trace_source(desk, receipt(desk, filename))


def test_ambiguous_and_corrupt_receipt(pair):
    _, desk = pair
    archive, _, target = pulled(pair)
    with desk.transaction():
        desk.event("imported", target, source="bridge", archive=archive.name)
    with pytest.raises(ValueError, match="ambiguous"):
        trace_source(desk, target)
    other = receipt(desk, archive.name)
    with desk.transaction():
        desk.db.execute("UPDATE events SET detail='?' WHERE game_id=?", (other,))
    with pytest.raises(ValueError, match="verify"):
        trace_source(desk, other)


@pytest.mark.parametrize(
    "field,value",
    [
        ("moves", ["e2e4", "e7e5"]),
        ("start_fen", "other"),
        ("rotated", False),
        ("times", []),
        ("draft", {"paths": []}),
    ],
)
def test_reject_mutated_recording(pair, field, value):
    _, desk = pair
    _, _, target = pulled(pair)
    with desk.transaction():
        game = desk.get(target)
        game[field] = value
        desk.save(game)
    with pytest.raises(ValueError, match="does not match"):
        trace_source(desk, target)


def test_reject_identity_mismatch_and_incorrect_origin(pair):
    _, desk = pair
    archive, _, target = pulled(pair)
    unknown = receipt(desk, archive.name, original_source="board")
    with pytest.raises(ValueError, match="does not match"):
        trace_source(desk, unknown)
    with desk.transaction():
        desk.db.execute("UPDATE games SET origin=NULL WHERE id=?", (unknown,))
        game = desk.get(target)
        game["uid"] = str(uuid.uuid4())
        desk.db.execute("UPDATE games SET data=? WHERE id=?", (json.dumps(game), target))
    for ident in (unknown, target):
        with pytest.raises(ValueError):
            trace_source(desk, ident)


@pytest.mark.parametrize("suffix", ["-shm", "-wal", "-journal"])
def test_reject_sidecars(pair, suffix):
    _, desk = pair
    archive, _, target = pulled(pair)
    archive.with_name(archive.name + suffix).touch()
    with pytest.raises(ValueError, match="sidecar"):
        trace_source(desk, target)


def test_reject_oversize_and_hardlink(pair, monkeypatch):
    _, desk = pair
    archive, _, target = pulled(pair)
    with monkeypatch.context() as m:
        m.setattr(transfer, "_MAX_BYTES", 512)
        with pytest.raises(ValueError, match="size"):
            trace_source(desk, target)
    archive.with_name("alias.db").hardlink_to(archive)
    with pytest.raises(ValueError, match="links"):
        trace_source(desk, target)


@pytest.mark.parametrize("folder_link", [True, False])
def test_linked_directory_or_archive(pair, tmp_path, folder_link):
    _, desk = pair
    folder = desk.path.parent / "archives"
    name = "bridge-" + "a" * 64 + ".sqlite3"
    link, dest = folder, tmp_path / "isolated"
    if folder_link:
        dest.mkdir()
    else:
        folder.mkdir()
        dest.touch()
        link = folder / name
    try:
        link.symlink_to(dest, target_is_directory=folder_link)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows account cannot create symbolic links")
        raise
    with pytest.raises(ValueError, match="links"):
        trace_source(desk, receipt(desk, name))


@pytest.mark.parametrize("kind", ["checksum", "wal", "format", "schema"])
def test_verify_file_before_reading_other_games(pair, tmp_path, kind):
    _, desk = pair
    folder = desk.path.parent / "archives"
    folder.mkdir()
    if kind == "format":
        data = b"not sqlite" * 128
    elif kind == "wal":
        with closing(Store(tmp_path / "wal.db")) as store:
            record(store)
        data = store.path.read_bytes()
        assert data[18:20] == b"\x02\x02"
    else:
        path = tmp_path / "other.db"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE games(id INTEGER PRIMARY KEY)")
        data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest() if kind != "checksum" else "7" * 64
    file = folder / f"bridge-{digest}.sqlite3"
    file.write_bytes(data)
    target = receipt(desk, file.name)
    with pytest.raises(ValueError):
        trace_source(desk, target)
    assert list(folder.iterdir()) == [file] and file.read_bytes() == data


def test_checking_file_does_not_hold_capture_lock(pair, monkeypatch):
    _, desk = pair
    archive, raw_id, target = pulled(pair)
    entered, resume = Event(), Event()
    original = transfer._same_archive

    def slow(*args):
        entered.set()
        assert resume.wait(timeout=5)
        original(*args)

    monkeypatch.setattr(transfer, "_same_archive", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(trace_source, desk, target)
        try:
            assert entered.wait(timeout=5)
            assert pool.submit(desk.counts).result(timeout=2)["games"] == 1
        finally:
            resume.set()
        assert pending.result(timeout=5) == (archive, raw_id)
