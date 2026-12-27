"""Portable exports checked with inline synthetic scores and python-chess."""

from io import StringIO

import chess
import chess.pgn
import pytest

from dgtledger.notation import export_pgn, parse_pgn


def read_export(text):
    stream = StringIO(text)
    game = chess.pgn.read_game(stream)
    assert game is not None and not game.errors
    assert chess.pgn.read_game(stream) is None
    return game


@pytest.mark.parametrize("result", ["1-0", "0-1", "1/2-1/2", "*"])
def test_unicode_position_notes_and_agreed_or_unfinished_result_stay_in_order(result):
    # Results may be agreed using the kings before the position is terminal.
    game = {
        "white": "Zoë",
        "black": "نديم",
        "event": "例の練習",
        "date": "2026.12.27",
        "result": result,
        "termination": "king gesture" if result != "*" else "reset",
        "moves": ["e2e4", "c7c5", "g1f3", "d7d6"],
        "notes": "练习 — راجع الوسط",
        "annotations": {
            "0": {"text": "Début ♟", "starred": False},
            "1": {"text": "الفكرة الأولى", "starred": True},
            "2": {"text": "応手", "starred": False},
            "4": {"text": "Fin de séance", "starred": False},
        },
    }
    output = export_pgn(game)
    external = read_export(output)
    assert external.headers["White"] == game["white"]
    assert external.headers["Black"] == game["black"]
    assert external.headers["Event"] == game["event"]
    assert external.headers["Result"] == result
    assert [move.uci() for move in external.mainline_moves()] == game["moves"]
    positions = [external, *external.mainline()]
    assert positions[0].comment == game["notes"] + " Début ♟"
    assert positions[1].comment == "Bookmarked. الفكرة الأولى"
    assert positions[2].comment == "応手"
    assert not positions[3].comment
    assert positions[4].comment == "Fin de séance"
    # A second common-tool export preserves the ordered score and comments.
    rewritten = external.accept(chess.pgn.StringExporter(columns=79))
    again = read_export(rewritten)
    assert [node.comment for node in [again, *again.mainline()]] == [
        node.comment for node in positions
    ]
    imported = parse_pgn(rewritten)[0]
    assert imported["moves"] == game["moves"] and imported["result"] == result


@pytest.mark.parametrize("depth", [None, 0, 18])
@pytest.mark.parametrize(
    "score",
    [
        "1. f3 e5 2. g4 Qh4# 0-1",
        "1. e4 e5 2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7# 1-0",
    ],
)
def test_final_checkmate_evaluation_preserves_optional_search_depth(score, depth):
    game = parse_pgn(score)[0]
    game["annotations"] = {
        str(len(game["moves"])): {"text": "Échec et mat — كش مات", "starred": True}
    }
    positions = [{"ply": ply} for ply in range(len(game["moves"]) + 1)]
    positions[-1].update(mate=0, depth=depth)
    output = export_pgn(game, {"engine": "Offline fixture", "positions": positions})
    external = read_export(output)
    end = external.end()
    assert end.board().is_checkmate()
    assert end.eval().white().mate() == 0
    assert end.eval_depth() == depth
    assert "Bookmarked. Échec et mat — كش مات" in end.comment
    rewritten = external.accept(chess.pgn.StringExporter(columns=79))
    assert read_export(rewritten).end().eval_depth() == depth
    imported = parse_pgn(rewritten)[0]
    assert imported["moves"] == game["moves"] and imported["result"] == game["result"]


def test_custom_black_start_keeps_move_numbers_and_position_notes():
    fen = "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"
    game = {
        "start_fen": fen,
        "moves": ["d4e3", "f2e3"],
        "annotations": {"1": {"text": "En passant — الأخذ بالتجاوز", "starred": False}},
    }
    output = export_pgn(game)
    external = read_export(output)
    assert external.headers["FEN"] == fen
    assert external.headers["SetUp"] == "1"
    assert external.board().turn == chess.BLACK and external.board().fullmove_number == 7
    assert external.next().comment == "En passant — الأخذ بالتجاوز"
    assert [move.uci() for move in external.mainline_moves()] == game["moves"]
    assert "7... dxe3" in output and "8. fxe3" in output
    assert parse_pgn(output)[0]["start_fen"] == fen
