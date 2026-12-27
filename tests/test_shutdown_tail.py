"""Observe a move, then lose the USB session before the quiet interval expires."""

from contextlib import closing

import chess
import pytest

from dgtledger.drafts import choices_for
from dgtledger.library import corrected_copy
from dgtledger.notation import export_pgn
from dgtledger.recorder import Recorder, board_for
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store

OBSERVED = "2026-06-01T13:00:00.000+00:00"
CLOCK = bytes.fromhex("8d 00 0a 21 23 45 02 34 56 0d")


def layout(score):
    board = chess.Board()
    for san in score.split():
        board.push_san(san)
    return "".join(str(board).split())


def dump(score, rotated=False):
    cells = layout(score)
    if rotated:
        cells = cells[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells)


def play(rec, moves, rotated=False):
    rec.status("connected", "Synthetic board", now=0)
    rec.feed(dump("", rotated), now=1)
    for n in range(1, len(moves.split()) + 1):
        rec.feed(dump(" ".join(moves.split()[:n]), rotated), now=n + 1)
        rec.tick(now=n + 1.6)


@pytest.mark.parametrize("stop", ["stopped", "disconnected", "power loss"])
@pytest.mark.parametrize("rotated", [True, False])
def test_reset_after_interruption_keeps_mate_only_as_a_draft(tmp_path, stop, rotated, monkeypatch):
    path = tmp_path / "mate.db"
    with closing(Store(path)) as store:
        rec = Recorder(store)
        play(rec, "f3 e5 g4", rotated)
        # Two actual field changes, no dump or move confirmation before shutdown.
        a, b = (60, 24) if rotated else (3, 39)
        with monkeypatch.context() as patch:
            patch.setattr("dgtledger.recorder.utc", lambda: OBSERVED)
            rec.feed(CLOCK + bytes([0x8E, 0, 5, a, 0, 0x8E, 0, 5, b, 12]), now=5)
        rec.tick(now=5.1)
        assert rec.candidate[0] == "d8h4"
        if stop != "power loss":
            rec.status(stop, "Synthetic shutdown", now=5.11)

    with closing(Store(path)) as store:
        rec = Recorder(store)
        rec.status("connected", "Recorder restarted", now=0)
        # No new move can be confirmed from the last run's candidate.
        assert rec.candidate is None and len(rec.game["moves"]) == 3
        rec.feed(dump("", not rotated), now=1)
        rec.tick(now=3)
        game = store.get(1)
        assert game["moves"] == ["f2f3", "e7e5", "g2g4"] and not game["live"]
        assert game["result"] == "*" and "Gap in sensor data" in game["flags"]
        assert "Check the last move before reset" in game["flags"]
        (event,) = [e for e in store.events(1) if e["kind"] == "pending_at_reset"]
        assert event["detail"]["observed"] == OBSERVED
        assert event["detail"]["clock"]["left"] == 2 * 3600 + 34 * 60 + 56
        assert not event["detail"]["returned"]
        (choice,) = choices_for(board_for(game), game["draft"])
        assert choice["line"] == game["moves"] + ["d8h4"] and choice["outcome"] == "0-1"
        copy = corrected_copy(store, 1, game["revision"], choice["line"], choice["outcome"])
        assert export_pgn(store.get(copy)).rstrip().endswith("1. f3 e5 2. g4 Qh4# 0-1")
        assert store.get(1) == game
        trace = sensor_trace(path, 1)
        assert trace["gaps"] and any(s["cells"] == layout("f3 e5 g4 Qh4#") for s in trace["steps"])
        assert rec.armed and not rec.draft
        rec.feed(dump("d4", not rotated), now=4)
        rec.tick(now=4.7)
        rec.status("stopped", "Done", now=5)
        game = store.get(rec.finish(rec.game_id, "*", rec.game["revision"]))
        assert game["moves"] == ["d2d4"] and not game.get("draft")


def test_confirming_the_same_position_uses_initial_observation_and_clock(tmp_path, monkeypatch):
    with closing(Store(tmp_path / "same.db")) as store:
        rec = Recorder(store)
        play(rec, "e4")
        with monkeypatch.context() as patch:
            patch.setattr("dgtledger.recorder.utc", lambda: OBSERVED)
            rec.feed(CLOCK + dump("e4 e5"), now=3)
        rec.status("disconnected", "USB gap", now=3.2)
        rec.status("connected", "Fresh board", now=10)
        rec.feed(dump("e4 e5"), now=11)
        rec.tick(now=11.4)
        assert rec.game["moves"] == ["e2e4"]
        rec.tick(now=11.6)
        assert rec.game["moves"] == ["e2e4", "e7e5"]
        assert rec.game["times"][-1]["at"] == OBSERVED
        assert rec.game["times"][-1]["clock"]["right"] == 3600 + 23 * 60 + 45
        rec.status("stopped", "Paused again", now=12)
        game = store.get(rec.finish(1, "*", rec.game["revision"]))
        assert not game.get("draft")


def test_observed_reply_remains_reviewable_without_a_new_reading(tmp_path):
    path = tmp_path / "offline.db"
    with closing(Store(path)) as store:
        rec = Recorder(store)
        play(rec, "")
        rec.feed(dump("e4") + dump("e4 e5"), now=2)
        assert rec.game["moves"] == ["e2e4"]
        rec.status("stopped", "Recorder off", now=2.1)
    with closing(Store(path)) as store:
        rec = Recorder(store)
        assert rec.candidate is None
        game = store.get(rec.finish(1, "1-0", rec.game["revision"]))
        assert game["moves"] == ["e2e4"] and game["result"] == "*"
        assert game["draft"]["reported_result"] == "1-0"
        (choice,) = choices_for(board_for(game), game["draft"])
        assert choice["line"] == ["e2e4", "e7e5"]


@pytest.mark.parametrize("new, expected", [("e4", ["e2e4"]), ("e4 c5", ["e2e4", "c7c5"])])
def test_contradictory_fresh_reading_discards_interrupted_move(tmp_path, new, expected):
    with closing(Store(tmp_path / "changed.db")) as store:
        rec = Recorder(store)
        play(rec, "e4")
        rec.feed(dump("e4 e5"), now=3)
        rec.status("disconnected", "USB gap", now=3.1)
        rec.status("connected", "Fresh board", now=6)
        rec.feed(dump(new), now=7)
        rec.tick(now=7.6)
        rec.status("stopped", "Done", now=8)
        game = store.get(rec.finish(1, "*", rec.game["revision"]))
        assert game["moves"] == expected and not game.get("draft")


@pytest.mark.parametrize("observed", [False, True])
def test_two_missing_plies_after_a_witnessed_move_are_for_review_only(tmp_path, observed):
    path = tmp_path / "reply.db"
    with closing(Store(path)) as store:
        rec = Recorder(store)
        play(rec, "e4")
        if observed:
            rec.feed(dump("e4 e5"), now=3)
        rec.status("stopped", "Interrupted", now=3.1)
    with closing(Store(path)) as store:
        rec = Recorder(store)
        rec.status("connected", "Fresh board", now=0)
        score = "e4 e5 Nf3 Nc6"
        for i, position in enumerate([score, score + " Bb5", score + " Bb5 a6"], 1):
            rec.feed(dump(position), now=2 * i)
            rec.tick(now=2 * i + 1.3)
            assert rec.issue and bool(rec.draft) == observed
            assert rec.game["moves"] == ["e2e4"] and len(rec.game["times"]) == 1
        rec.feed(dump(""), now=9)
        rec.tick(now=11)
        game = store.get(1)
        assert game["moves"] == ["e2e4"] and game["result"] == "*"
        if observed:
            (choice,) = choices_for(board_for(game), game["draft"])
            assert choice["san"] == ["e5", "Nf3", "Nc6", "Bb5", "a6"]
        else:
            assert not game.get("draft")
