"""An offline recorder can reconnect to Wi-Fi with an inaccurate system clock."""

from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace

import chess
import pytest

from dgtledger.batch import export_games
from dgtledger.library import edit_game
from dgtledger.notation import parse_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.runtime import Runtime
from dgtledger.search import rows_for
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store, new_game, utc


@pytest.mark.parametrize("corrected", ["2026.10.30", "2026-10-30"])
def test_search_existing_and_edited_dates_and_export_by_played_date(tmp_path, corrected):
    with closing(Store(tmp_path / "desktop.db")) as store:
        with store.transaction():
            g = store.insert(new_game("bridge", date="2026-08-05", moves=["e2e4", "c7c5"]))

        def matches(query):
            return [item["id"] for item in rows_for(store, query=query)]

        assert matches("2026.08.05") == matches("2026-08-05") == [g["id"]]
        edit_game(Runtime(store), g["id"], g["revision"], {"date": corrected})
        assert matches("2026.10.30") == matches("2026-10-30") == [g["id"]]
        assert matches("2026.08") == matches("2026-08") == []
        text, included, omitted = export_games(store, "2026.10.30")
        assert (included, omitted) == (1, 0)
        assert parse_pgn(text)[0]["date"] == "2026.10.30"
        assert export_games(store, "2026.08.05") == ("", 0, 0)


@pytest.fixture
def offline(tmp_path, monkeypatch):
    # Simulate both clock sources *inside* the recorder. No process-wide time changes.
    start = datetime(2026, 10, 29, 16, 12, tzinfo=UTC).timestamp()
    clock = SimpleNamespace(elapsed=0, correction=0)

    def wall():
        return start + clock.elapsed + clock.correction

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(wall(), tz)

    monkeypatch.setattr("dgtledger.store.datetime", Clock)
    times = SimpleNamespace(time=wall, monotonic=lambda: clock.elapsed)
    monkeypatch.setattr("dgtledger.recorder.time", times)
    with closing(Store(tmp_path / "pi.db")) as store:
        rec = Recorder(store)
        rec.status("connected", "Test board")
        yield rec, clock


def feed(rec, clock, moves="", *, settle=True):
    board = chess.Board()
    for token in moves.split():
        board.push_san(token)
    clock.elapsed += 10
    rec.feed(b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board)))
    if settle:
        clock.elapsed += 2
        rec.tick()


@pytest.mark.parametrize("shift", [-370 * 86400, 86 * 86400])
def test_midgame_jump_preserves_readings_and_warns_once(offline, shift):
    rec, clock = offline
    feed(rec, clock)
    feed(rec, clock, "e4", settle=False)
    observed = utc()
    clock.elapsed += 2
    rec.tick()
    original_date = rec.game["date"]
    clock.correction = shift
    feed(rec, clock, "e4 e5", settle=False)
    reply = utc()
    clock.elapsed += 2
    rec.tick()
    feed(rec, clock, "e4 e5 Nf3")
    assert rec.state()["phase"] == "recording"
    gid = rec.finish(rec.game_id, "*", rec.game["revision"])
    game = rec.store.get(gid)
    assert game["date"] == original_date
    assert game["times"][0]["at"] == game["started"] == observed
    assert game["times"][1]["at"] == reply
    assert game["moves"] == ["e2e4", "e7e5", "g1f3"]
    assert game["ended"] == utc()
    assert len(game["flags"]) == 1 and "Game details" in game["flags"][0]
    assert [r["id"] for r in rows_for(rec.store, by="flagged")] == [gid]
    events = [e for e in rec.store.events(gid) if e["kind"] == "check_recorder_time"]
    assert len(events) == 1 and events[0]["detail"]["seconds"] == shift
    trace = sensor_trace(rec.store.path, gid)
    assert not trace["gaps"]
    assert [s["ply"] for s in trace["steps"] if s["kind"] == "move"] == [1, 2, 3]

    # Starting the next game after synchronisation must not inherit an alert.
    feed(rec, clock)
    feed(rec, clock, "c4")
    assert rec.game["flags"] == []


@pytest.mark.parametrize("stage", ["opening", "finish"])
def test_clock_jump_across_first_settle_or_manual_finish(offline, stage):
    rec, clock = offline
    feed(rec, clock)
    feed(rec, clock, "d4", settle=stage != "opening")
    clock.correction = -86400
    clock.elapsed += 1
    rec.tick()
    gid = rec.finish(rec.game_id, "*", rec.game["revision"])
    saved = rec.store.get(gid)
    assert saved["ended"] < saved["started"]
    assert len(saved["flags"]) == 1 and "Game details" in saved["flags"][0]


def test_no_warning_for_idle_correction_or_long_game(offline):
    rec, clock = offline
    feed(rec, clock)
    clock.correction = 7 * 86400
    feed(rec, clock, "d4")
    clock.elapsed += 3 * 3600
    clock.correction += 300
    feed(rec, clock, "d4 d5")
    gid = rec.finish(rec.game_id, "*", rec.game["revision"])
    assert rec.store.get(gid)["flags"] == []
