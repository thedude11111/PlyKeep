"""Abrupt phone journal exits on either side of the reset transaction."""

import json
import os
from contextlib import closing
from multiprocessing import get_context
from unittest.mock import patch

import chess
import pytest

from android.app.src.main.python import mobile
from dgtledger.backup import verify
from dgtledger.reconcile import cells_for
from dgtledger.sensor_trace import sensor_trace

# Leave one completed score, play a second game and return the pawns separately.
READINGS = ("", "c4", "", "e4", "e4 e5", "e4", "")


def dump(line):
    board = chess.Board()
    for san in line.split():
        board.push_san(san)
    return b"\x86\0\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board)[::-1])


def play(phone, clock, line):
    clock.return_value += 0.7
    phone.receive(dump(line))
    clock.return_value += 1.8
    phone.step()


def interrupt(path, before):
    def stop_at_commit(sql):
        if sql == "COMMIT":
            os._exit(41)

    with patch.object(mobile.time, "monotonic", return_value=20.0) as clock:
        phone = mobile.Ledger(path)
        phone.connect()
        for line in READINGS[:-1]:
            play(phone, clock, line)
        assert json.loads(phone.state())["resetting"]
        # The final raw reading commits separately, before the reset settles.
        clock.return_value += 0.7
        phone.receive(dump(READINGS[-1]))
        if before:
            phone.store.db.set_trace_callback(stop_at_commit)
        clock.return_value += 1.8
        phone.step()
        os._exit(42)  # No state publication, disconnect or SQLite close.


@pytest.mark.parametrize("before", [True, False], ids=["before-commit", "after-commit"])
def test_phone_recovers_reset_and_starts_a_separate_game(tmp_path, before):
    path = tmp_path / "phone.db"
    child = get_context("spawn").Process(target=interrupt, args=(path, before))
    child.start()
    child.join(timeout=20)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail("Synthetic phone subprocess did not finish")
    assert child.exitcode == (41 if before else 42)

    with (
        patch.object(mobile.time, "monotonic", return_value=1.0) as clock,
        closing(mobile.Ledger(path)) as phone,
    ):
        store = phone.store
        previous, uid = store.get(1)["uid"], store.get(2)["uid"]
        state = json.loads(phone.state())
        assert state["closed"] == (previous if before else uid)
        assert state["line"] == (["e4", "e5"] if before else [])
        raw = store.db.execute("SELECT raw FROM chunks ORDER BY id")
        assert [row[0] for row in raw] == [dump(line) for line in READINGS]
        if before:
            assert mobile.snapshot(path, tmp_path / "waiting.db", True, previous) == ""

        phone.connect()
        play(phone, clock, "")
        state = json.loads(phone.state())
        assert state["phase"] == "ready" and state["closed"] == uid
        saved = store.get(2)
        assert saved["moves"] == ["e2e4", "e7e5"] and saved["result"] == "*"
        assert saved["termination"] == "pieces reset" and not saved.get("draft")
        assert saved["flags"] == (["Gap in sensor data"] if before else [])
        reset = tmp_path / "reset.db"
        assert mobile.snapshot(path, reset, True, previous) == uid
        assert verify(reset)["games"] == 1
        trace = sensor_trace(path, 2)
        assert trace["gaps"] == int(before) and sensor_trace(reset, 2) == trace

        play(phone, clock, "f3")
        assert json.loads(phone.state())["closed"] == uid
        assert mobile.snapshot(path, tmp_path / "playing.db", True, uid) == ""
        for line in ("f3 e5", "f3 e5 g4", "f3 e5 g4 Qh4#"):
            play(phone, clock, line)
        mate = store.get(3)
        assert mate["moves"] == ["f2f3", "e7e5", "g2g4", "d8h4"]
        assert mate["result"] == "0-1" and not mate["flags"]
        assert json.loads(phone.state())["closed"] == mate["uid"]
        archive = tmp_path / "mate.db"
        assert mobile.snapshot(path, archive, True, uid) == mate["uid"]
        assert verify(archive)["games"] == 1
        replay = sensor_trace(archive, 3)
        assert replay == sensor_trace(path, 3) and replay["gaps"] == 0
        assert [s["ply"] for s in replay["steps"] if s["kind"] == "move"] == [1, 2, 3, 4]
        assert store.get(2) == saved and sensor_trace(path, 2) == trace
