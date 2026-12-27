"""Incremental Android packages, using only disposable synthetic USB journals."""

import hashlib
import sqlite3
from contextlib import closing, contextmanager

import chess
import pytest

from android.app.src.main.python import mobile
from dgtledger import backup, transfer
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source


def dump(line=""):
    board = chess.Board()
    for san in line.split():
        board.push_san(san)
    return b"\x86\0\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board))


def play(rec, line, now):
    rec.feed(dump(line), now=now)
    rec.tick(now=now + 1)


def finish(rec):
    return rec.finish(
        rec.game_id, "*", rec.game["revision"] if rec.game else 0, draft_key=rec.draft_key()
    )


@pytest.fixture
def recorded(tmp_path):
    with closing(Store(tmp_path / "phone.sqlite3")) as store:
        rec = Recorder(store)
        rec.status("connected", "Synthetic USB", now=0)
        play(rec, "", 1)
        play(rec, "e4", 3)
        first = finish(rec)
        play(rec, "", 5)
        yield store, rec, first


@contextmanager
def opened(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        yield db


def receive(pc, path):
    with path.open("rb") as stream:
        return transfer.receive(
            pc,
            stream,
            size=path.stat().st_size,
            digest=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


def test_multiple_new_games_preserve_original_ids_traces_and_phone(recorded, tmp_path):
    store, rec, first = recorded
    previous = store.get(first)["uid"]
    play(rec, "d4", 7)
    second = finish(rec)
    play(rec, "", 9)
    play(rec, "c4", 11)
    third = finish(rec)
    before = backup.private_copy(store.path, tmp_path / "before.sqlite3").read_bytes()
    target = tmp_path / "incremental.sqlite3"
    assert mobile.snapshot(store.path, target, True, previous) == store.get(third)["uid"]
    assert backup.verify(target)["games"] == 2
    with opened(target) as db:
        assert db.execute("SELECT id FROM games ORDER BY id").fetchall() == [(second,), (third,)]
        assert db.execute("PRAGMA freelist_count").fetchone() == (0,)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("SELECT * FROM settings").fetchall() == list(
            map(tuple, store.db.execute("SELECT * FROM settings"))
        )
    assert backup.private_copy(store.path, tmp_path / "after.sqlite3").read_bytes() == before
    with closing(Store(tmp_path / "pc" / "library.sqlite3")) as pc:
        result = receive(pc, target)
        assert result["imported"] == 2
        for ident, original in zip(result["ids"], (second, third), strict=True):
            assert sensor_trace(*trace_source(pc, ident)) == sensor_trace(store.path, original)
        repeat = receive(pc, target)
        assert repeat["imported"] == 0 and repeat["skipped"] == 2
        assert repeat["archive"] == result["archive"]


@pytest.mark.parametrize("previous", ["", "missing", None, 123, "' OR 1=1 --"])
def test_wrong_or_missing_cursor_keeps_full_copy(recorded, tmp_path, previous):
    store, rec, _ = recorded
    play(rec, "d4", 7)
    last = finish(rec)
    target = tmp_path / "fallback.sqlite3"
    assert mobile.snapshot(store.path, target, True, previous) == store.get(last)["uid"]
    assert backup.verify(target)["games"] == 2


@pytest.mark.parametrize("problem", ["missing", "duplicate", "null", "absent_chunk", "future"])
def test_unreliable_finished_boundary_falls_back(recorded, tmp_path, problem):
    store, rec, first = recorded
    previous = store.get(first)["uid"]
    play(rec, "d4", 7)
    finish(rec)
    with store.transaction():
        if problem == "missing":
            store.db.execute(
                "UPDATE events SET kind='unknown' WHERE game_id=? AND kind='finished'", (first,)
            )
        elif problem == "duplicate":
            store.event("finished", first)
        elif problem in {"null", "absent_chunk"}:
            store.db.execute(
                "UPDATE events SET rx_boundary=? WHERE game_id=? AND kind='finished'",
                (None if problem == "null" else 999999, first),
            )
        else:
            store.db.execute(
                "UPDATE events SET game_id=999 WHERE game_id=? AND kind='finished'", (first,)
            )
            store.event("finished", first)
    target = tmp_path / "full.sqlite3"
    mobile.snapshot(store.path, target, True, previous)
    assert backup.verify(target)["games"] == 2


def test_manual_new_pairing_and_no_new_games_keep_full_export(recorded, tmp_path):
    store, rec, first = recorded
    previous = store.get(first)["uid"]
    no_new = tmp_path / "no-new.sqlite3"
    assert mobile.snapshot(store.path, no_new, True, previous) == previous
    assert backup.verify(no_new)["games"] == 1
    play(rec, "d4", 7)
    finish(rec)
    for name, automatic, cursor in (("manual", False, previous), ("pairing", True, "")):
        target = tmp_path / f"{name}.sqlite3"
        mobile.snapshot(store.path, target, automatic, cursor)
        assert backup.verify(target)["games"] == 2


@pytest.mark.parametrize("pending", ["live", "opening", "draft"])
def test_pending_capture_still_defers(recorded, tmp_path, pending):
    store, rec, first = recorded
    if pending == "live":
        play(rec, "d4", 7)
        previous = store.active()["uid"]  # A live UID is never a valid previous cursor.
    else:
        previous = store.get(first)["uid"]
        with store.transaction():
            store.set_setting(pending, {"pending": True})
    assert mobile.snapshot(store.path, tmp_path / "waiting.sqlite3", True, previous) == ""


def test_lost_receipt_resends_same_package_without_acknowledging_later_game(recorded, tmp_path):
    store, rec, first = recorded
    previous = store.get(first)["uid"]
    play(rec, "d4", 7)
    second = finish(rec)
    a, b = tmp_path / "a.sqlite3", tmp_path / "b.sqlite3"
    assert mobile.snapshot(store.path, a, True, previous) == store.get(second)["uid"]
    assert mobile.snapshot(store.path, b, True, previous) == store.get(second)["uid"]
    assert a.read_bytes() == b.read_bytes()
    original = a.read_bytes()
    play(rec, "", 9)
    play(rec, "c4", 11)
    third = finish(rec)
    c = tmp_path / "c.sqlite3"
    assert mobile.snapshot(store.path, c, True, previous) == store.get(third)["uid"]
    assert a.read_bytes() == original
    assert backup.verify(c)["games"] == 2
    with closing(Store(tmp_path / "pc" / "library.sqlite3")) as pc:
        assert receive(pc, a)["imported"] == 1
        assert receive(pc, b)["imported"] == 0
        assert receive(pc, c)["imported"] == 1


def test_new_file_excludes_old_game_bytes_and_old_raw_pages(recorded, tmp_path):
    store, rec, _ = recorded
    marker = "old-private-game-content-" * 30
    play(rec, "d4", 7)
    old = rec.game_id
    with store.transaction():
        rec.game["notes"] = marker
        store.save(rec.game)
        store.chunk(marker.encode(), old, 8)
        for n in range(2600):
            store.chunk(dump("d4"), old, 8 + n / 10000)
            store.event("sent", old, hex="42")
    finish(rec)
    previous = store.get(old)["uid"]
    play(rec, "", 10)
    play(rec, "e4", 12)
    second = finish(rec)
    full = backup.private_copy(store.path, tmp_path / "full.sqlite3")
    target = tmp_path / "small.sqlite3"
    mobile.snapshot(store.path, target, True, previous)
    assert target.stat().st_size < full.stat().st_size
    assert marker.encode() not in target.read_bytes()
    with opened(target) as db:
        assert db.execute("PRAGMA freelist_count").fetchone() == (0,)
        assert db.execute("SELECT id FROM games").fetchall() == [(second,)]


def test_reconnect_fragmentation_and_gap_replay_is_identical(recorded, tmp_path):
    store, rec, first = recorded
    play(rec, "d4", 7)
    rec.status("disconnected", "Synthetic unplug", now=9)
    rec.status("connected", "Synthetic reconnect", now=10)
    wire = dump("d4 d5")
    for index, byte in enumerate(wire):
        rec.feed(bytes([byte]), now=11 + index / 1000)
    rec.tick(now=13)
    second = finish(rec)
    target = tmp_path / "gap.sqlite3"
    mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    expected = sensor_trace(store.path, second)
    assert expected["gaps"]
    assert sensor_trace(target, second) == expected


def test_restart_mid_game_keeps_runs_and_gap_replay(recorded, tmp_path):
    store, rec, first = recorded
    previous, source = store.get(first)["uid"], store.path
    play(rec, "d4", 7)
    store.close()
    with closing(Store(source)) as restarted:
        rec = Recorder(restarted)
        rec.status("connected", "Synthetic new process", now=0)
        play(rec, "d4 d5", 2)
        second = finish(rec)
        assert "Gap in sensor data" in restarted.get(second)["flags"]
        target = tmp_path / "restart.sqlite3"
        mobile.snapshot(source, target, True, previous)
        assert sensor_trace(target, second) == sensor_trace(source, second)


@pytest.mark.parametrize("kind", ["started", "finished"])
def test_new_game_without_recorded_boundaries_uses_full_copy(recorded, tmp_path, kind):
    store, rec, first = recorded
    play(rec, "d4", 7)
    second = finish(rec)
    with store.transaction():
        store.db.execute(
            "UPDATE events SET kind='missing' WHERE game_id=? AND kind=?", (second, kind)
        )
    target = tmp_path / "incomplete-boundary.sqlite3"
    mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    assert backup.verify(target)["games"] == 2


def test_closed_recovery_draft_retains_unallocated_opening_bytes(recorded, tmp_path):
    store, rec, first = recorded
    play(rec, "d4 d5", 7)
    assert rec.draft and not rec.game
    second = finish(rec)
    target = tmp_path / "draft.sqlite3"
    mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    assert store.get(second)["draft"]
    assert sensor_trace(target, second) == sensor_trace(store.path, second)
    assert transfer._inspect(target)[0]


def test_shared_read_boundary_stays_shared_in_incremental_package(recorded, tmp_path):
    store, rec, first = recorded
    for index, line in enumerate(["f3", "f3 e5", "f3 e5 g4", "f3 e5 g4 Qf6"]):
        play(rec, line, 7 + 2 * index)
    rec.feed(dump("f3 e5 g4 Qh4#") + dump() + dump("e4"), now=15)
    rec.tick(now=16)
    assert finish(rec) == 3
    target = tmp_path / "shared.sqlite3"
    mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    for game in (2, 3):
        for path in (store.path, target):
            with pytest.raises(ValueError, match="overlaps two games"):
                sensor_trace(path, game)


def test_incremental_destination_is_never_replaced(recorded, tmp_path):
    store, rec, first = recorded
    play(rec, "d4", 7)
    finish(rec)
    target = tmp_path / "existing.sqlite3"
    mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    original = target.read_bytes()
    with pytest.raises(FileExistsError):
        mobile.snapshot(store.path, target, True, store.get(first)["uid"])
    assert target.read_bytes() == original


def test_writes_during_snapshot_do_not_enter_pinned_view(recorded, tmp_path, monkeypatch):
    store, rec, first = recorded
    play(rec, "d4", 7)
    second = finish(rec)
    copy = mobile._incremental

    def write_then_copy(db, destination, boundary):
        play(rec, "", 9)
        play(rec, "c4", 11)
        finish(rec)
        copy(db, destination, boundary)

    monkeypatch.setattr(mobile, "_incremental", write_then_copy)
    target = tmp_path / "pinned.sqlite3"
    assert (
        mobile.snapshot(store.path, target, True, store.get(first)["uid"])
        == store.get(second)["uid"]
    )
    assert backup.verify(target)["games"] == 1
    with opened(target) as db:
        assert db.execute("SELECT id FROM games").fetchall() == [(second,)]
