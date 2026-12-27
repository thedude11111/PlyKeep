"""Intermediate contacts during castling, using synthetic DGT readings only."""

from contextlib import closing

import chess
import pytest

from dgtledger.recorder import Recorder
from dgtledger.store import Store

SHORT = "Nf3 Nf6 g3 g6 Bg2 Bg7"
LONG = "d4 d5 Nc3 Nc6 Bf4 Bf5 Qd2 Qd7"
SYMBOLS = ".PRNBKQprnbkq"


@pytest.fixture(params=[False, True], ids=["normal", "rotated"])
def rec(tmp_path, request):
    with closing(Store(tmp_path / "castle.db")) as store:
        r = Recorder(store)
        r.status("connected", "Synthetic board", now=0)
        start = "".join(str(chess.Board()).split())
        wire = start[::-1] if request.param else start
        r.feed(b"\x86\x00\x43" + bytes(map(SYMBOLS.index, wire)), now=1)
        assert r.rotated == request.param
        yield r


def fields(rec, changes, at):
    data = bytearray()
    for edit in changes.split():
        i = chess.square_mirror(chess.parse_square(edit[:2]))
        data.extend([0x8E, 0, 5, 63 - i if rec.rotated else i, SYMBOLS.index(edit[2])])
    rec.feed(bytes(data), now=at)


def play(rec, score):
    board = chess.Board()
    for at, san in enumerate(score.split(), 2):
        move = board.push_san(san)
        piece = board.piece_at(move.to_square).symbol()
        fields(rec, f"{move.uci()[:2]}. {move.uci()[2:]}{piece}", at)
        rec.tick(now=at + 0.6)
    assert rec.game["moves"] == [move.uci() for move in board.move_stack]
    return board


@pytest.mark.parametrize(
    "opening, pause, finish, castle",
    [
        (SHORT, "Rg1", "g1. f1R e1. g1K", "O-O"),
        (SHORT + " d3", "Rg8", "g8. f8r e8. g8k", "O-O"),
        (LONG, "Rb1", "b1. d1R e1. c1K", "O-O-O"),
        (LONG, "Rc1", "c1. d1R e1. c1K", "O-O-O"),
        (LONG + " a3", "Rb8", "b8. d8r e8. c8k", "O-O-O"),
        (LONG + " a3", "Rc8", "c8. d8r e8. c8k", "O-O-O"),
    ],
)
def test_completed_castle_replaces_only_the_rook_contact(rec, opening, pause, finish, castle):
    board = play(rec, f"{opening} {pause}")
    contact = board.pop()
    board.push_san(castle)
    fields(rec, finish, len(board.move_stack) + 2)
    rec.tick(now=len(board.move_stack) + 2.6)

    saved = rec.store.active()
    assert saved["moves"] == [move.uci() for move in board.move_stack]
    assert len(saved["times"]) == len(saved["moves"])
    assert "Verify adjusted move" in saved["flags"]
    assert rec.board.fen() == board.fen() and not rec.issue
    adjustments = [e["detail"] for e in rec.store.events() if e["kind"] == "adjustment"]
    assert [(a["previous"], a["replacement"]) for a in adjustments] == [
        (contact.uci(), board.peek().uci())
    ]


@pytest.mark.parametrize(
    "pause, finish, delay", [("Rh3", "h3. f1R e1. g1K", 1), ("Rg1", "g1. f1R e1. g1K", 4)]
)
def test_off_path_or_late_castle_needs_review(rec, pause, finish, delay):
    board = play(rec, f"{SHORT} h4 d6 {pause}")
    at = len(board.move_stack) + 1 + delay
    fields(rec, finish, at)
    rec.tick(now=at + 1.3)
    assert rec.issue["kind"] == "unresolved"
    assert rec.store.active()["moves"] == [move.uci() for move in board.move_stack]


def test_rook_contact_can_be_an_ordinary_move(rec):
    play(rec, f"{SHORT} Rg1 d5")
    assert not rec.game["flags"] and not rec.issue


@pytest.mark.parametrize("castle", [False, True])
def test_king_crosses_a_stalemate_position_while_castling(rec, castle):
    # Kf1 would stalemate Black. O-O moves the rook too, opening h8 for the king.
    board = play(
        rec,
        "h4 g5 hxg5 h6 gxh6 Rxh6 Nf3 Rg6 e3 Rg3 fxg3 f5 Be2 f4 exf4 e5 fxe5 Nf6 "
        "exf6 Qxf6 d4 Bb4+ c3 Qxf3 Bxf3 d5 cxb4 Nc6 Bxd5 Nxd4 Qxd4 Bg4 Qxg4 a5 "
        "bxa5 Rxa5 Bxb7 Rxa2 Rxa2 c5 Qc4 Kd7 Qxc5 Ke6 Qe5+ Kf7 Qe7+ Kg8",
    )
    at = len(board.move_stack) + 2
    fields(rec, "e1. f1K", at)
    rec.tick(now=at + 0.6)
    assert not rec.last_game_id and rec.candidate[0] == "e1f1"

    if castle:
        fields(rec, "f1. g1K h1. f1R g8. h8k", at + 0.7)
        rec.tick(now=at + 1.3)
        saved = rec.store.active()
        assert saved["moves"][-2:] == ["e1g1", "g8h8"]
        assert not saved["flags"] and not rec.last_game_id
    else:
        rec.tick(now=at + 3.1)
        saved = rec.store.get(rec.last_game_id)
        assert saved["moves"][-1] == "e1f1"
        assert saved["result"] == "1/2-1/2" and saved["termination"] == "stalemate"
