"""Cold phone restarts and archive eligibility using disposable synthetic USB data."""

import json
from contextlib import closing

import chess
import pytest

from android.app.src.main.python import mobile
from dgtledger.reconcile import cells_for
from dgtledger.sensor_trace import sensor_trace


def dump(line=""):
    board = chess.Board()
    for san in line.split():
        board.push_san(san)
    return b"\x86\0\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board))


class Phone:
    def __init__(self, path):
        self.path = path
        self.now = 10.0
        self.ledger = mobile.Ledger(path)

    def restart(self):
        # No disconnect callback: simulate a process exit after committed USB reads.
        self.ledger.close()
        self.now = 1.0
        self.ledger = mobile.Ledger(self.path)

    def connect(self):
        self.ledger.connect()

    def read(self, line="", settle=0.6):
        self.now += 0.7
        self.ledger.receive(dump(line))
        if settle is not None:
            self.now += settle
            self.ledger.step()

    def finish(self):
        rec = self.ledger.rec
        response = self.command(
            op="finish",
            game_id=rec.game_id,
            result="*",
            revision=rec.game["revision"] if rec.game else 0,
            draft_key=rec.draft_key(),
        )
        return self.ledger.store.get(response)

    def command(self, **body):
        result = json.loads(self.ledger.command(json.dumps(body)))
        assert "error" not in result, result
        return result["value"]


@pytest.fixture
def phone(tmp_path, monkeypatch):
    value = Phone(tmp_path / "synthetic-phone.sqlite3")
    monkeypatch.setattr(mobile.time, "monotonic", lambda: value.now)
    try:
        value.connect()
        value.read()
        value.read("e4")
        value.finish()
        value.read()
        yield value
    finally:
        value.ledger.close()


def pending(phone, kind):
    phone.read("d4 d5" if kind == "draft" else "d4", None if kind == "opening" else 1.5)
    store, rec = phone.ledger.store, phone.ledger.rec
    assert bool(rec.game) == (kind == "live")
    assert bool(store.setting("opening")) == (kind == "opening")
    assert bool(rec.draft) == (kind == "draft")


@pytest.mark.parametrize("kind", ["live", "opening", "draft"])
@pytest.mark.parametrize("previous", ["", "acknowledged"])
def test_pending_capture_defers_without_allocating_full_archive(
    phone, tmp_path, monkeypatch, kind, previous
):
    store = phone.ledger.store
    previous = store.get(1)["uid"] if previous else ""
    pending(phone, kind)
    before = store.counts(), store.setting("library_revision")

    def no_copy(*args, **kwargs):
        pytest.fail("An unfinished recording must wait before allocating a full archive")

    monkeypatch.setattr(mobile.backup, "private_copy", no_copy)
    target = tmp_path / "deferred.sqlite3"
    assert mobile.snapshot(phone.path, target, True, previous) == ""
    assert not target.exists()
    assert (store.counts(), store.setting("library_revision")) == before


def test_new_capture_during_full_copy_still_defers_from_copied_view(phone, tmp_path, monkeypatch):
    original = mobile.backup.private_copy

    def start_then_copy(source, destination):
        pending(phone, "live")
        return original(source, destination)

    monkeypatch.setattr(mobile.backup, "private_copy", start_then_copy)
    target = tmp_path / "started-during-copy.sqlite3"
    assert mobile.snapshot(phone.path, target, True) == ""
    with closing(mobile.Ledger(target)) as archived:
        assert archived.rec.game["moves"] == ["d2d4"]


@pytest.mark.parametrize("kind", ["opening", "live", "draft"])
def test_cold_restart_keeps_unfinished_capture_until_finished(phone, tmp_path, kind):
    previous = phone.ledger.store.get(1)["uid"]
    pending(phone, kind)
    before = phone.ledger.store.counts()
    phone.restart()
    assert phone.ledger.store.counts()["chunks"] == before["chunks"]
    assert mobile.snapshot(phone.path, tmp_path / "waiting.sqlite3", True, previous) == ""

    # A manual backup must still preserve the unfinished recording for recovery.
    manual = tmp_path / "manual.sqlite3"
    assert mobile.snapshot(phone.path, manual) == previous
    with closing(mobile.Ledger(manual)) as archived:
        assert archived.store.counts()["chunks"] == before["chunks"]
        assert bool(archived.rec.game) == (kind == "live")
        assert bool(archived.store.setting("opening")) == (kind == "opening")
        assert bool(archived.rec.draft) == (kind == "draft")

    if kind != "draft":
        phone.connect()
        phone.read("d4")
    finished = phone.finish()
    target = tmp_path / "finished.sqlite3"
    assert mobile.snapshot(phone.path, target, True, previous) == finished["uid"]
    with closing(mobile.Ledger(target)) as archived:
        assert archived.store.get(finished["id"]) == finished
    assert sensor_trace(target, finished["id"]) == sensor_trace(phone.path, finished["id"])


@pytest.mark.parametrize("automatic", [False, True])
def test_completed_report_and_score_survive_snapshot_during_replacement_review(
    phone, tmp_path, automatic
):
    previous = phone.ledger.store.get(1)["uid"]
    phone.read("d4")
    finished = phone.finish()
    phone.ledger.disconnect()
    ident = finished["id"]
    run = phone.command(op="review", mode="start", id=ident)
    board = chess.Board()
    for ply in range(run["total"]):
        best = next(iter(board.legal_moves)).uci()
        result = phone.command(
            op="review",
            mode="step",
            id=ident,
            token=run["token"],
            ply=ply,
            info=f"info depth 8 score cp 20 pv {best}",
        )
        if ply < len(finished["moves"]):
            board.push_uci(finished["moves"][ply])
    report = result["report"]

    replacement = phone.command(op="review", mode="start", id=ident)
    phone.command(
        op="review",
        mode="step",
        id=ident,
        token=replacement["token"],
        ply=0,
        info="info depth 8 score cp 90 pv e2e4",
    )
    target = tmp_path / "reviewing.sqlite3"
    assert mobile.snapshot(phone.path, target, automatic, previous) == finished["uid"]
    with closing(mobile.Ledger(target)) as archived:
        assert archived.store.get(ident) == dict(finished, analysed=True)
        assert archived.store.analysis(ident) == report
        assert archived._review_run is None
    phone.restart()
    assert phone.command(op="review", mode="load", id=ident) == {"report": report}
    assert sensor_trace(target, ident) == sensor_trace(phone.path, ident)
