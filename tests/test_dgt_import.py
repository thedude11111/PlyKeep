"""Synthetic positions for redundant origin hints observed in DGT LiveChess ePGN."""

from io import StringIO

import chess
import chess.pgn
import pytest

from dgtledger.notation import correction_move, export_pgn, parse_pgn

# Both pieces attack the destination. Moving one would expose its king.
KNIGHTS = "4r1k1/8/8/8/8/8/2N1N3/4K3 w - - 0 1"
CAPTURE = "4r1k1/8/8/8/3p4/8/2N1N3/4K3 w - - 0 1"
RANK = "6k1/3n4/8/3n4/8/1Q6/8/K7 b - - 1 12"
QUEENS = "Q7/7k/8/8/4r3/4Q3/4K3/8 w - - 0 1"
ROOKS = "4r1k1/8/8/3r4/8/1B6/8/K7 b - - 0 1"


@pytest.mark.parametrize(
    "fen,spelling,canonical,uci",
    [
        (KNIGHTS, "Ncd4", "Nd4", "c2d4"),
        (CAPTURE, "Ncxd4", "Nxd4", "c2d4"),
        (RANK, "N7f6", "Nf6", "d7f6"),
        (QUEENS, "Qaa7+", "Qa7+", "a8a7"),
        (QUEENS, "Qaa7", "Qa7+", "a8a7"),
        (ROOKS, "Red8", "Rd8", "e8d8"),
    ],
)
def test_redundant_origin_on_legal_piece_move(fen, spelling, canonical, uci):
    raw = f'[SetUp "1"]\n[FEN "{fen}"]\n\n{spelling} *'
    (game,) = parse_pgn(raw)
    assert game["original"] == raw and game["moves"] == [uci]
    clean = export_pgn(game)
    assert canonical in clean and spelling not in clean
    independent = chess.pgn.read_game(StringIO(clean))
    assert independent and not independent.errors
    assert list(independent.mainline_moves()) == [chess.Move.from_uci(uci)]
    with pytest.raises(ValueError):
        correction_move(chess.Board(fen), spelling)


def test_file_header_once_and_wrapped_clocks_preserve_original():
    first = (
        '[ePGN "0.1;DGT LiveChess/2.2.7"]\r\n[Event "Test"]\r\n[Date "2026.12.05"]\r\n'
        '[Round "1.1"]\r\n[Result "1/2-1/2"]\r\n\r\n1. e4 {[%clk 01:29:52]} '
        "{[%emt\r\n00:00:08]} e5 1/2-1/2\r\n\r\n"
    )
    second = (
        '[Event "Test"]\r\n[WhiteClock "00:21:00"]\r\n[Result "*"]\r\n'
        f'[FEN "{RANK}"]\r\n\r\n12... N7f6 {{[%emt 00:00:13]}} *\r\n'
    )
    games = parse_pgn(first + second)
    assert [g["original"] for g in games] == [first, second]
    assert [g["result"] for g in games] == ["1/2-1/2", "*"]
    assert games[1]["moves"] == ["d7f6"]


@pytest.mark.parametrize(
    "fen,movetext",
    [
        (KNIGHTS, "Ned4"),  # Pinned
        (KNIGHTS, "Nbd4"),  # Empty origin file
        (KNIGHTS, "N3d4"),  # Empty origin rank
        (KNIGHTS, "Ncxd4"),  # Invented capture
        (KNIGHTS, "Ncd4+"),
        (KNIGHTS, "Ncd4#"),
        (CAPTURE, "Ncd4"),  # Missing capture
        (QUEENS, "Qaa7#"),  # Check, no mate
        (RANK, "Nd7f6"),  # Long algebraic notation
        (RANK, "d7f6"),  # UCI input
        ("6k1/8/8/8/8/8/8/1N2KN2 w - - 0 1", "N1d2"),  # Both legal
        ("7k/p7/8/5b2/8/4K3/8/8 w - - 0 1", "Ke4 Ke5+"),  # Possible result gesture
        (chess.STARTING_FEN, "e2e4"),
        (chess.STARTING_FEN, "ee4"),
        (chess.STARTING_FEN, "N1-f3"),
    ],
)
def test_redundant_origin_does_not_repair_invalid_input(fen, movetext):
    with pytest.raises(ValueError):
        parse_pgn(f'[FEN "{fen}"]\n\n{movetext} *')
