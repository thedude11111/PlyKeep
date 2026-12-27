"""Staggered physical resets through the DGT decoder, in disposable journals."""

import hashlib
from contextlib import closing

import chess
import pytest

from dgtledger import backup, transfer
from dgtledger.recorder import START, Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source

CODES = ".PRNBKQprnbkq"


class Board:
    """Feed individual field changes and corroborate settled positions with full reports."""

    def __init__(self, store, rotated):
        self.rec = Recorder(store)
        self.rotated = rotated
        self.cells = list(START)
        self.now = 1.0
        self.rec.status("connected", "Synthetic DGT", now=0)
        self.dump()

    def dump(self):
        self.rec.dump_request.clear()
        wire = self.cells[::-1] if self.rotated else self.cells
        self.rec.feed(b"\x86\x00\x43" + bytes(CODES.index(p) for p in wire), now=self.now)

    def change(self, *edits, hold=1.4):
        for edit in edits:
            i = chess.square_mirror(chess.parse_square(edit[:2]))
            self.cells[i] = edit[2]
            wire = 63 - i if self.rotated else i
            self.now += 0.04
            self.rec.feed(bytes([0x8E, 0, 5, wire, CODES.index(edit[2])]), now=self.now)
        end = self.now + hold
        self.rec.tick(now=self.now + 0.27)
        self.now += 0.31
        self.dump()
        self.rec.tick(now=self.now + 0.2)
        self.now = end
        self.rec.tick(now=end)
        if self.rec.dump_request.is_set():
            self.dump()
            self.rec.tick(now=end)

    def opening(self):
        # During a slide the destination sensor can switch on before its neighbour clears.
        self.change("e2.", "e3P", "e4P", "e3.")
        self.change("e7.", "e5p")
        assert self.rec.game["moves"] == ["e2e4", "e7e5"]
        self.now += 2

    def reset_game(self):
        assert "".join(self.cells) == START
        assert self.rec.state()["phase"] == "ready" and not self.rec.game
        assert len(self.rec.store.listing()) == 1
        game = self.rec.store.get(self.rec.last_game_id)
        assert not game["live"] and game["termination"] == "pieces reset"
        assert game["result"] == "*" and game["rotated"] == self.rotated
        return game


@pytest.fixture(params=[False, True], ids=["normal", "rotated"])
def board(request, tmp_path):
    with closing(Store(tmp_path / "phone.db")) as store:
        yield Board(store, request.param)


@pytest.mark.parametrize("black_first", [False, True], ids=["white-first", "black-first"])
def test_staggered_reset_keeps_confirmed_score_and_exact_readings(board, tmp_path, black_first):
    board.opening()
    rec = board.rec
    prior = rec.store.get(rec.game_id)
    white, black = ("e3P", "e4.", "e3.", "e2P"), ("e5.", "e7p")
    first, second = (black, white) if black_first else (white, black)
    board.change(*first)
    assert rec.game_id == prior["id"] and rec.game["moves"] == prior["moves"]
    board.change(*second, hold=1.8)
    saved = board.reset_game()
    assert saved["moves"] == prior["moves"] and saved["times"] == prior["times"]

    archive = backup.snapshot(rec.store.path, tmp_path / "copy.db")
    payload = archive.read_bytes()
    with closing(Store(tmp_path / "pc" / "desktop.db")) as pc, archive.open("rb") as stream:
        receipt = transfer.receive(
            pc, stream, size=len(payload), digest=hashlib.sha256(payload).hexdigest()
        )
        assert receipt["imported"] == 1 and not receipt["conflicts"] and not receipt["active"]
        (game_id,) = receipt["ids"]
        assert pc.get(game_id)["termination"] == "pieces reset"
        trace = sensor_trace(*trace_source(pc, game_id))
        assert trace == sensor_trace(rec.store.path, saved["id"])
        assert trace["gaps"] == 0 and trace["readings"] == 13
        assert [s["text"] for s in trace["steps"] if s["kind"] == "move"] == [
            "Recorded e4",
            "Recorded e5",
        ]
        assert trace["steps"][-1]["cells"] == START

    board.change("d2.", "d4P")
    assert rec.game_id != saved["id"] and rec.game["moves"] == ["d2d4"]
    assert not rec.game["flags"] and rec.store.get(saved["id"]) == saved
    assert not saved.get("draft") and not saved["flags"]


def test_returning_captured_pawns_and_survivors_in_stages(board):
    line = chess.Board()
    for san in ["e4", "d5", "exd5", "c6", "dxc6", "bxc6", "d4", "e6"]:
        line.push_san(san)
        board.cells = list("".join(str(line).split()))
        board.now += 1
        board.dump()
        board.rec.tick(now=board.now + 0.6)
    assert board.rec.game["moves"] == [m.uci() for m in line.move_stack]
    board.now += 4
    board.change("d4.", "d2P")
    board.change("d7p")
    board.change("e6.", "e7p")
    board.change("e2P")
    board.change("c6.", "b7p")
    board.change("c7p", hold=1.8)
    saved = board.reset_game()
    assert saved["moves"] == [m.uci() for m in line.move_stack]
    assert not saved.get("draft") and not saved["flags"]


@pytest.mark.parametrize("problem", ["off-home", "gap", "draft"])
def test_returning_home_cannot_clear_earlier_uncertainty(board, problem):
    board.opening()
    rec = board.rec
    if problem == "off-home":
        board.change("e4.", "b3P")
        assert rec.issue
        board.change("b3.", "e2P")
    elif problem == "gap":
        rec.status("disconnected", "Cable removed", now=board.now)
        rec.status("connected", "Restored", now=board.now + 0.1)
        board.now += 1
        board.dump()
        board.change("e4.", "e2P")
    else:
        # Two plies visible only in a single full reading.
        line = chess.Board()
        for san in ["e4", "e5", "a4", "h5"]:
            line.push_san(san)
        board.cells = list("".join(str(line).split()))
        board.dump()
        board.now += 1.4
        rec.tick(now=board.now)
        assert rec.draft
        board.change("a4.", "a2P", "h5.", "h7p")
        board.change("e4.", "e2P")
    board.change("e5.", "e7p", hold=1.8)
    saved = board.reset_game()
    assert saved["moves"] == ["e2e4", "e7e5"] and saved["flags"]
    if problem == "gap":
        assert "Gap in sensor data" in saved["flags"]
    elif problem == "draft":
        assert saved.get("draft")


def test_one_pawn_home_then_restored_does_not_split_or_rewind_the_score(board):
    board.opening()
    ident = board.rec.game_id
    board.change("e5.", "e7p")
    board.change("e7.", "e5p")
    board.change("g1.", "f3N")
    assert board.rec.game_id == ident
    assert board.rec.game["moves"] == ["e2e4", "e7e5", "g1f3"]
    assert not board.rec.issue and not board.rec.game["flags"]


def test_immediate_reverse_slide_does_not_rewrite_the_last_ply(board):
    board.change("e2.", "e4P", hold=0.8)
    board.change("e7.", "e5p", hold=0.8)
    prior = board.rec.store.get(board.rec.game_id)
    # A passing contact on e6 is also a legal alternative to the last move.
    board.change("e5.", "e6p", "e6.", "e7p", hold=0.8)
    board.change("e4.", "e2P", hold=1.8)
    saved = board.reset_game()
    assert saved["moves"] == prior["moves"] and saved["times"] == prior["times"]
    assert not saved["flags"] and not saved.get("draft")


def test_new_game_between_polls_after_a_corroborated_reset(board):
    board.opening()
    board.change("e4.", "e2P")
    state = board.rec.state()
    assert state["resetting"] and not state["issue"]
    board.change("e5.", "e7p", hold=0.65)
    assert board.rec.state()["last_reset"]
    board.change("d2.", "d4P", hold=0.65)
    second = board.rec.game
    assert second["moves"] == ["d2d4"] and second["id"] != board.rec.last_game_id
    assert not board.rec.state()["last_reset"]
    board.rec.finish(second["id"], "1-0", second["revision"])
    for ident, score in ((1, ["e4", "e5"]), (2, ["d4"])):
        steps = sensor_trace(board.rec.store.path, ident)["steps"]
        assert [s["text"] for s in steps if s["kind"] == "move"] == [
            "Recorded " + san for san in score
        ]


def test_incomplete_reset_returns_to_attention_and_then_resolves(board):
    board.opening()
    board.change("e4.", "e2P", hold=4.3)
    assert not board.rec.state()["resetting"] and board.rec.issue
    assert board.rec.game and not board.rec.last_game_id
    board.change("e5.", "e7p", hold=1.8)
    assert not board.reset_game()["flags"]


def test_reset_needs_a_complete_fresh_reading_and_no_pending_frame(board):
    board.opening()
    r = board.rec
    rows = [chess.square_mirror(chess.parse_square(s)) for s in ("e4", "e2", "e5", "e7")]
    for square, symbol in zip(rows, ".P.p", strict=True):
        index = 63 - square if board.rotated else square
        r.feed(bytes((0x8E, 0, 5, index, CODES.index(symbol))), now=board.now)
    r.tick(now=board.now + 2)
    assert r.game and r.dump_request.is_set()
    board.cells = list(START)
    board.now += 2.1
    board.dump()
    r.feed(b"\x8e\x00\x05", now=board.now + 0.1)
    r.tick(now=board.now + 0.2)
    assert r.game and r.dump_request.is_set()
    r.feed(bytes([63 - rows[1] if board.rotated else rows[1], 1]), now=board.now + 0.3)
    r.tick(now=board.now + 5)
    assert r.game
    board.now += 5.1
    board.dump()
    r.tick(now=board.now + 0.01)
    assert not board.reset_game()["flags"]
