"""Minimal live mirroring from disposable synthetic USB recordings only."""

import json
from contextlib import closing

import chess
import pytest

from android.app.src.main.python import mobile
from dgtledger.reconcile import cells_for
from dgtledger.recorder import START
from dgtledger.store import new_game


def packet(cells):
    return b"\x86\0\x43" + bytes(".PRNBKQprnbkq".index(piece) for piece in cells)


def field(square, piece="."):
    index = chess.square_mirror(chess.parse_square(square))
    return bytes([0x8E, 0, 5, index, ".PRNBKQprnbkq".index(piece)])


class Bench:
    def __init__(self, phone):
        self.phone = phone
        self.now = 10.0

    def live(self):
        self.phone.state()
        value = json.loads(self.phone.live())
        assert set(value) == {"phase", "moves", "result"}
        assert value["phase"] in {
            "ready",
            "recording",
            "attention",
            "result",
            "saved",
            "setup",
            "checking",
            "syncing",
            "stopped",
        }
        assert value["result"] == "*" or value["phase"] == "saved"
        return value

    def wire(self, cells):
        self.phone.receive(packet(cells))

    def connect(self, cells=START):
        self.phone.connect()
        self.now += 0.7
        self.wire(cells)

    def settle(self, seconds=0.6):
        self.now += seconds
        self.phone.step()

    def move(self, uci):
        board = self.phone.rec.board.copy()
        board.push_uci(uci)
        self.now += 0.4
        self.wire(cells_for(board))
        self.settle()

    def finish(self, result="*"):
        rec = self.phone.rec
        rec.finish(
            rec.game_id,
            result,
            rec.game["revision"] if rec.game else 0,
            draft_key=rec.draft_key(),
        )


@pytest.fixture
def bench(tmp_path, monkeypatch):
    with closing(mobile.Ledger(tmp_path / "synthetic-phone.sqlite3")) as phone:
        value = Bench(phone)
        monkeypatch.setattr(mobile.time, "monotonic", lambda: value.now)
        yield value


def expected(phase, moves=(), result="*"):
    return {"phase": phase, "moves": list(moves), "result": result}


def test_empty_lifecycle_and_fresh_start(bench):
    p = bench.phone
    assert bench.live() == expected("stopped")
    p.connect()
    assert bench.live() == expected("syncing")
    bench.now += 0.7
    setup = chess.Board()
    setup.remove_piece_at(chess.A2)
    bench.wire(cells_for(setup))
    assert bench.live() == expected("setup")
    bench.wire(START)
    assert bench.live() == expected("ready")
    p.receive(field("e2"))
    assert bench.live() == expected("checking")
    bench.wire(START)
    assert bench.live() == expected("ready")
    bench.now += 5.1
    assert bench.live() == expected("checking")
    p.disconnect("Synthetic unplug")
    assert bench.live() == expected("stopped")


@pytest.mark.parametrize("rotated", [False, True])
def test_only_confirmed_moves_and_no_transient_lift_or_proposal(bench, rotated):
    bench.connect(START[::-1] if rotated else START)
    assert bench.live() == expected("ready")
    board = chess.Board()
    board.push_uci("e2e4")
    bench.now += 0.4
    cells = cells_for(board)
    bench.wire(cells[::-1] if rotated else cells)
    assert bench.live() == expected("checking")
    bench.settle()
    assert bench.live() == expected("recording", ["e2e4"])
    lifted = cells.replace("p", ".", 1)
    bench.wire(lifted[::-1] if rotated else lifted)
    assert bench.live() == expected("recording", ["e2e4"])
    bench.wire(cells[::-1] if rotated else cells)
    assert bench.live() == expected("recording", ["e2e4"])
    board.push_uci("e7e5")
    cells = cells_for(board)
    bench.wire(cells[::-1] if rotated else cells)
    assert bench.live() == expected("recording", ["e2e4"])
    bench.settle()
    assert bench.live() == expected("recording", ["e2e4", "e7e5"])


def test_no_recent_full_report_or_real_issue_marks_last_score(bench):
    bench.connect()
    bench.move("e2e4")
    current = cells_for(bench.phone.rec.board)
    bench.now += 5.1
    assert bench.live() == expected("attention", ["e2e4"])
    bench.wire(current)
    assert bench.live() == expected("recording", ["e2e4"])
    bench.wire(current.replace("p", ".", 1))
    bench.settle(1.3)
    assert bench.live() == expected("attention", ["e2e4"])


def test_active_score_survives_sync_and_flags_require_attention(bench):
    bench.connect()
    bench.move("e2e4")
    bench.phone.disconnect("Synthetic unplug")
    assert bench.live() == expected("stopped")
    bench.phone.connect()
    assert bench.live() == expected("attention", ["e2e4"])
    bench.now += 0.7
    bench.wire(cells_for(bench.phone.rec.board))
    assert bench.live() == expected("attention", ["e2e4"])


def test_draft_has_only_confirmed_prefix(bench):
    bench.connect()
    bench.move("e2e4")
    board = bench.phone.rec.board.copy()
    board.push_uci("c7c5")
    board.push_uci("g1f3")
    bench.wire(cells_for(board))
    bench.settle(1.4)
    assert bench.phone.rec.draft
    assert bench.live() == expected("attention", ["e2e4"])
    bench.finish("1-0")
    assert bench.live() == expected("attention", ["e2e4"])
    bench.now += 6
    assert bench.live() == expected("attention", ["e2e4"])
    bench.wire(START)
    assert bench.live() == expected("ready")


@pytest.mark.parametrize("first", ["white", "black"])
def test_staggered_return_mirrors_the_last_score_until_ready(bench, first):
    bench.connect()
    moves = ["e2e4", "e7e5"]
    for move in moves:
        bench.move(move)
    remaining = chess.Board()
    if first == "white":
        remaining.turn = chess.BLACK
    remaining.push_uci(moves[1 if first == "white" else 0])
    bench.wire(cells_for(remaining))
    bench.settle(1.45)
    assert json.loads(bench.phone.state())["resetting"]
    assert bench.live() == expected("recording", moves)
    assert not bench.phone.closed_uid
    bench.wire(START)
    bench.settle(1.8)
    assert bench.live() == expected("ready")
    assert json.loads(bench.phone.state())["last_reset"]
    saved = bench.phone.store.get(1)
    assert bench.phone.closed_uid == saved["uid"] and not saved["flags"]
    assert saved["termination"] == "pieces reset" and saved["result"] == "*"
    assert bench.phone._review_game(1)["moves"] == moves
    bench.move("d2d4")
    assert bench.live() == expected("recording", ["d2d4"])


def test_saved_mate_has_full_line_and_expires_with_its_position(bench):
    bench.connect()
    moves = ["f2f3", "e7e5", "g2g4", "d8h4"]
    for move in moves:
        bench.move(move)
    assert bench.live() == expected("saved", moves, "0-1")
    mate = cells_for(bench.phone.rec.board)
    bench.now += 5.1
    assert bench.live() == expected("setup")
    bench.wire(mate)
    assert bench.live() == expected("saved", moves, "0-1")
    bench.wire(mate.replace("q", "."))
    assert bench.live() == expected("setup")
    bench.wire(mate)
    assert bench.live() == expected("setup")
    bench.wire(START)
    assert bench.live() == expected("ready")
    bench.move("e2e4")
    assert bench.live() == expected("recording", ["e2e4"])


@pytest.mark.parametrize(
    "white,black,result",
    [("e4", "d5", "1-0"), ("d4", "e5", "0-1"), ("d4", "d5", "1/2-1/2")],
)
def test_pending_king_result_and_confirmed_gesture_ending(bench, white, black, result):
    p = bench.phone
    bench.connect()
    bench.move("g1f3")
    bench.now += 0.4
    p.receive(field("e1") + field("e8") + field(white, "K") + field(black, "k"))
    assert bench.live() == expected("result", ["g1f3"])
    signal = p.rec.physical
    bench.now += 5.1
    bench.wire(signal)
    p.step()
    assert not p.rec.game
    assert bench.live() == expected("saved", ["g1f3"], result)
    saved = json.loads(p.state())
    assert saved["phase"] == "saved" and saved["saved_result"] == result
    assert saved["cells"] == signal
    bench.now += 5.1
    assert "saved_result" not in json.loads(p.state())
    bench.wire(signal)
    assert json.loads(p.state())["saved_result"] == result
    p.receive(field(white))
    assert bench.live() == expected("setup")
    bench.wire(signal)
    assert "saved_result" not in json.loads(p.state())
    bench.wire(START)
    assert bench.live() == expected("ready")


@pytest.mark.parametrize("published", [False, True])
def test_clearing_and_replacing_pieces_between_reads_ends_the_acknowledgement(bench, published):
    p = bench.phone
    bench.connect()
    bench.move("g1f3")
    p.receive(field("e1") + field("e8") + field("d4", "K") + field("d5", "k"))
    signal = p.rec.physical
    bench.now += 5.1
    bench.wire(signal)
    p.step()
    if published:
        assert bench.live() == expected("saved", ["g1f3"], "1/2-1/2")
    p.receive(field("a2") + field("a2", "P"))
    bench.wire(signal)
    assert bench.live() == expected("setup")
    assert "saved_result" not in json.loads(p.state())
    assert p.store.get(1)["result"] == "1/2-1/2"


def test_flagged_king_signal_never_shows_an_unqualified_save(bench):
    p = bench.phone
    bench.connect()
    bench.move("g1f3")
    with p.store.transaction():
        p.rec._flag("Check the opening")
    p.receive(field("e1") + field("e8") + field("d4", "K") + field("d5", "k"))
    bench.now += 5.1
    bench.wire(p.rec.physical)
    p.step()
    assert p.store.get(1)["termination"] == "king gesture"
    assert bench.live() == expected("attention", ["g1f3"])
    assert "saved_result" not in json.loads(p.state())


def test_nonstandard_score_is_never_published(bench):
    bench.connect()
    board = chess.Board()
    board.remove_piece_at(chess.A2)
    game = new_game(start_fen=board.fen(), moves=["e2e4"])
    with bench.phone.store.transaction():
        bench.phone.rec.game = bench.phone.store.insert(game, live=True)
    board.push_uci("e2e4")
    bench.phone.rec.board = board
    bench.wire(cells_for(board))
    assert bench.live() == expected("attention")


def test_flagged_closed_score_retains_prefix_and_no_result(bench):
    bench.connect()
    bench.move("e2e4")
    rec = bench.phone.rec
    with bench.phone.store.transaction():
        rec._flag("Synthetic warning")
    assert bench.live() == expected("attention", ["e2e4"])
    bench.finish("1-0")
    assert bench.live() == expected("attention", ["e2e4"])
    bench.now += 5.1
    assert bench.live() == expected("attention", ["e2e4"])
    bench.phone.disconnect("Synthetic unplug")
    assert bench.live() == expected("stopped")
    bench.connect(cells_for(rec.board))
    assert bench.live() == expected("setup")


def test_unallocated_draft_never_promotes_inferred_moves(bench):
    bench.connect()
    board = chess.Board()
    board.push_uci("e2e4")
    board.push_uci("e7e5")
    bench.wire(cells_for(board))
    bench.settle(1.4)
    assert bench.phone.rec.draft and not bench.phone.rec.game
    assert bench.live() == expected("attention")
    bench.finish("1/2-1/2")
    assert bench.live() == expected("attention")


def test_live_reuses_snapshot_without_db_reads_or_private_fields(bench, monkeypatch):
    bench.connect()
    bench.move("e2e4")
    game = bench.phone.rec.game
    game.update(white="private-player", black="other-private-player", notes="private-note")
    assert bench.live() == expected("recording", ["e2e4"])
    original = bench.phone.live()

    def forbidden(*args, **kwargs):
        raise AssertionError("Live polling must not access the database or replay a score")

    monkeypatch.setattr(bench.phone.store, "get", forbidden)
    monkeypatch.setattr(bench.phone.rec, "state", forbidden)
    monkeypatch.setattr(mobile, "encode", forbidden)
    for _ in range(20):
        assert bench.phone.live() is original
    assert "private" not in original
