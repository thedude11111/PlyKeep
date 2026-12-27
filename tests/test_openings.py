"""Saved-game opening labels and transpositions."""

import chess
import pytest

from dgtledger.openings import opening


def moves(line):
    board = chess.Board()
    return [board.push_san(san).uci() for san in line.split()]


@pytest.mark.parametrize(
    ("line", "eco", "name"),
    [
        ("e4 e5 Nf3 Nc6 Bc4", "C50", "Italian Game"),
        ("e4 e5 Nf3 Nc6 Bb5", "C60", "Ruy Lopez"),
        ("e4 c5", "B20", "Sicilian Defense"),
        ("e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6", "B90", "Sicilian Defense: Najdorf Variation"),
        ("h4", "A00", "Kádas Opening"),
        ("Nc3 e5 f4 exf4 e4", "A00", "Van Geet Opening: Nowokunski Gambit"),
        (
            (
                "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 O-O c3 d5 exd5 Nxd5 "
                "Nxe5 Nxe5 Rxe5 c6 d4 Bd6 Re1 Qh4 g3 Qh3 Be3 Bg4 Qd3 Rae8 Nd2 Re6 a4 Qh5"
            ),
            "C89",
            "Ruy Lopez: Marshall Attack, Main Line, Spassky Variation",
        ),
    ],
)
def test_named_position(line, eco, name):
    line_moves = moves(line)
    assert opening(chess.STARTING_FEN, line_moves) == {
        "eco": eco,
        "name": name,
        "ply": len(line_moves),
    }


def test_transposition_and_unlisted_continuation():
    expected = {
        "eco": "D37",
        "name": "Queen's Gambit Declined: Three Knights Variation",
        "ply": 7,
    }
    standard = moves("d4 Nf6 c4 e6 Nf3 d5 Nc3")
    alternative = moves("Nf3 Nf6 d4 d5 c4 e6 Nc3 h5")
    assert opening(chess.STARTING_FEN, standard) == expected
    assert opening(chess.STARTING_FEN, alternative) == expected


def test_en_passant_changes_the_position():
    # The same pieces on the same squares, but e4 was played before the knight.
    without_ep = moves("e4 e5 f4 exf4 Nc3")
    result = opening(chess.STARTING_FEN, without_ep)
    assert result == {"eco": "C33", "name": "King's Gambit Accepted: Mason-Keres Gambit", "ply": 5}


def test_castling_rights_change_the_position():
    # The final piece placement looks like the Italian Game, but White lost castling.
    line = moves("e4 e5 Nf3 Nc6 Ke2 Nf6 Ke1 Ng8 Bc4")
    result = opening(chess.STARTING_FEN, line)
    assert result["ply"] < 9
    assert result["name"] != "Italian Game"


def test_skip_custom_fen_and_bad_records():
    game = chess.Board()
    game.push_san("e4")
    assert opening(game.fen(), ["c7c5"]) is None
    assert opening(chess.STARTING_FEN, []) is None
    for invalid in ["e2e4", "0000", "c5", "hello"]:
        assert opening(chess.STARTING_FEN, ["e2e4", invalid]) is None
