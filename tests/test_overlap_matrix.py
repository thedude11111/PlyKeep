"""End-to-end checks for unmonitored games on a single USB board."""

from contextlib import closing
from itertools import permutations

import chess
import pytest

from dgtledger.drafts import choices_for
from dgtledger.recorder import Recorder, board_for
from dgtledger.store import Store


@pytest.fixture
def recorder(tmp_path):
    with closing(Store(tmp_path / "board.db")) as store:
        r = Recorder(store)
        r.status("connected", "Synthetic board", now=0)
        r.feed(dump(chess.Board()), now=1)
        yield r


def position(san):
    b = chess.Board()
    for move in san.split():
        b.push_san(move)
    return b


def dump(board, rotated=False):
    cells = "".join(str(board).split())
    if rotated:
        cells = cells[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(c) for c in cells)


def observe(r, board, at, *, rotated=False, delay=0.65):
    r.feed(dump(board, rotated), now=at)
    r.tick(now=at + delay)


def check_archived(r, board, *, draft=True):
    assert r.last_game_id and not r.game and not r.draft
    saved = r.store.get(r.last_game_id)
    truth = [move.uci() for move in board.move_stack]
    assert not saved["live"] and saved["result"] == "*"
    if draft:
        assert saved["flags"] and len(saved["moves"]) < len(truth)
        choices = choices_for(board_for(saved), saved["draft"])
        assert [choice["line"] for choice in choices] == [truth]
    else:
        assert not saved.get("draft") and saved["moves"] == truth
    return saved


def test_overlapping_openings_saved_across_repeated_resets(recorder):
    """Every ordering of two lifts and two placements, with no user intervention."""
    r = recorder
    # This test checks reconstruction across 24 games, not power-loss durability.
    # Keep WAL transactions but avoid a physical disk flush on each synthetic packet.
    r.store.db.execute("PRAGMA synchronous=NORMAL")
    edits = [("e2", 0), ("e4", 1), ("e7", 0), ("e5", 7)]
    for n, order in enumerate(permutations(edits)):
        rotated = bool(n % 2)
        at = 2 + n * 16
        b = position("e4 e5")
        data = bytearray()
        for square, code in order:
            i = chess.square_mirror(chess.parse_square(square))
            data.extend([0x8E, 0, 5, 63 - i if rotated else i, code])
        r.feed(bytes(data) + dump(b, rotated), now=at)
        r.tick(now=at + 0.65)
        for move in [
            "Nf3",
            "Nc6",
            "Bb5",
            "a6",
            "Ba4",
            "Nf6",
            "O-O",
            "Be7",
            "Re1",
            "b5",
            "Bb3",
            "d6",
        ]:
            b.push_san(move)
            at += 1
            observe(r, b, at, rotated=rotated)
        observe(r, chess.Board(), at + 1, rotated=not rotated, delay=2)
        # Only a fully observed e4 before any black edit proves both plies.
        saw_e4 = set(order[:2]) == set(edits[:2])
        saved = check_archived(r, b, draft=not saw_e4)
        assert saved["rotated"] == rotated
    assert r.store.counts()["games"] == 24


@pytest.mark.parametrize("reply", ["Nf3", "Nf6"])
def test_subsequent_reply_distinguishes_sliding_pawn_after_replug(recorder, reply):
    r = recorder
    observe(r, position("e3"), 2)
    observe(r, position("e4 e5"), 6)
    assert len(choices_for(r.board, r.draft)) == 2
    r.status("disconnected", "Unplugged", now=7)
    r.status("connected", "Replugged", now=8)
    r.feed(dump(chess.Board()), now=8.1)  # Ignore stale input during startup.
    b = position("e4 e5" if reply == "Nf3" else "e3 e5 e4")
    b.push_san(reply)
    observe(r, b, 9)
    # Skip another intermediate position after the first gap has narrowed.
    next_pair = ("Nc6", "Bb5") if reply == "Nf3" else ("Nc3", "Nc6")
    for move in next_pair:
        b.push_san(move)
    observe(r, b, 10)
    observe(r, chess.Board(), 11, delay=2)
    check_archived(r, b)


@pytest.mark.parametrize("pending, observed", [("e3", "e4 e5"), ("e4", "e4 e5 Nf3")])
def test_pending_opening_does_not_block_a_later_full_snapshot(recorder, pending, observed):
    r = recorder
    observe(r, position(pending), 2, delay=0.2)
    b = position(observed)
    observe(r, b, 2.3)
    tail = ("Nf3", "Nc6", "Bb5") if b.turn else ("Nc6", "Bb5")
    for at, move in enumerate(tail, 4):
        b.push_san(move)
        observe(r, b, at)
    observe(r, chess.Board(), 8, delay=2)
    check_archived(r, b)


def test_legal_return_to_start_does_not_split_a_draft(recorder):
    r = recorder
    b = position("Nf3 Nf6")
    observe(r, b, 2)
    b.push_san("Ng1")
    observe(r, b, 3)
    b.push_san("Ng8")
    observe(r, b, 4, delay=2)
    b.push_san("e4")
    observe(r, b, 7)
    observe(r, chess.Board(), 8, delay=2)
    assert r.store.counts()["games"] == 1
    check_archived(r, b)
