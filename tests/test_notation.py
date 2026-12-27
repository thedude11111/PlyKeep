"""PGN interoperability tests with inline, disposable games."""

from io import StringIO

import chess
import chess.pgn
import pytest

from dgtledger import notation
from dgtledger.notation import export_pgn, parse_pgn


@pytest.fixture
def record():
    return {
        "event": "Friday at home",
        "site": "Example Club",
        "date": "2026.12.26",
        "round": "1.3",
        "white": "José",
        "black": "ليلى",
        "result": "0-1",
        "start_fen": chess.STARTING_FEN,
        "moves": ["f2f3", "e7e5", "g2g4", "d8h4"],
        "notes": "A short game.",
    }


def read_elsewhere(text):
    handle = StringIO(text)
    game = chess.pgn.read_game(handle)
    assert game and not game.errors
    assert chess.pgn.read_game(handle) is None
    return game


def test_standard_export_is_plain_replayable_and_round_trips(record):
    text = export_pgn(record)
    assert text.splitlines()[:8] == [
        '[Event "Friday at home"]',
        '[Site "Example Club"]',
        '[Date "2026.12.26"]',
        '[Round "1.3"]',
        '[White "José"]',
        '[Black "ليلى"]',
        '[Result "0-1"]',
        "",
    ]
    assert text.endswith("1. f3 e5 2. g4 Qh4# 0-1\n\n")
    assert parse_pgn(text) == [dict(record, original=text)]
    assert read_elsewhere(text).end().board().is_checkmate()


def test_livechess_style_combined_file_keeps_clocks_and_unknown_tags():
    first = (
        '\ufeff% export\r\n[Event "Club"]\r\n[White "A"]\r\n[Board "17"]\r\n'
        '[Result "1/2-1/2"]\r\n\r\n'
        "1.e4 {[%clk 0:04:59]} 1... e5 $1 2.Nf3!? ; clock correction\r\n"
        "Nc6 {comment\n\ninside} 1/2-1/2\r\n\r\n"
    )
    second = '[Event "Club"] [Black "B"]\n\n1.d4 Nf6 *'
    games = parse_pgn(first + second)
    assert [g["original"] for g in games] == [first, second]
    assert games[0]["moves"] == ["e2e4", "e7e5", "g1f3", "b8c6"]
    assert games[0]["result"] == "1/2-1/2"
    assert games[1]["moves"] == ["d2d4", "g8f6"]
    assert games[1]["black"] == "B"
    assert games[1]["white"] == "?"
    assert games[1]["date"] == "????.??.??"


def test_custom_start_black_to_move_and_en_passant():
    fen = "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"
    text = f'[SetUp "1"]\n[FEN "{fen}"]\n\n7...dxe3 8.fxe3 *'
    (game,) = parse_pgn(text)
    assert game["moves"] == ["d4e3", "f2e3"]
    output = export_pgn(game)
    assert f'[FEN "{fen}"]' in output and '[SetUp "1"]' in output
    assert "7... dxe3 8. fxe3 *" in output
    assert read_elsewhere(output).end().board().piece_at(chess.E3) == chess.Piece.from_symbol("P")


def test_underpromotion_and_zero_castling():
    (promotion,) = parse_pgn('[FEN "7k/P7/8/8/8/8/8/7K w - - 0 10"]\n\n10. a8=N *')
    assert promotion["moves"] == ["a7a8n"]
    (castle,) = parse_pgn("1.e4 e5 2.Nf3 Nc6 3.Bc4 Bc5 4.0-0 *")
    assert castle["moves"][-1] == "e1g1"
    assert "4. O-O *" in export_pgn(castle)


def test_comment_and_header_content_cannot_add_moves_headers_or_eval(record):
    game = dict(
        record,
        white='A "quote" \\ B\r\n[Result "1-0"]',
        site="a\u2028b\u0000c",
        notes='} 1. e4 * { [%eval 100.00] \n[Event "fake"]',
    )
    output = export_pgn(game)
    assert output.count('\n[Result "') == 1
    assert "[%eval" not in output
    assert '\n[Event "' not in output
    assert read_elsewhere(output).end().board().is_checkmate()
    (parsed,) = parse_pgn(output)
    assert parsed["white"] == 'A "quote" \\ B [Result "1-0"]'
    assert parsed["site"] == "a b c"
    assert parsed["moves"] == record["moves"]


@pytest.mark.parametrize("other", ["e2e1q", "g7g8", "g7e7"])
def test_played_checkmate_never_has_a_preferred_replacement(other):
    (game,) = parse_pgn('[FEN "8/1P4r1/8/4K1k1/P7/8/4p3/2rq4 b - - 6 78"]\n\n78... Re7# 0-1')
    analysis = {
        "engine": "Stockfish",
        "positions": [
            {"ply": 0, "mate": -1, "best": other},
            {"ply": 1, "mate": 0},
        ],
    }
    final = read_elsewhere(export_pgn(game, analysis)).end()
    assert final.board().is_checkmate()
    assert final.eval().white().mate() == 0
    assert "preferred" not in final.comment
    assert ("Another checkmate is e1=Q#." in final.comment) == (other == "e2e1q")


def test_analysis_attaches_to_correct_ply_from_white_perspective(record):
    analysis = {
        "engine": "Stockfish",
        "positions": [
            {"ply": 0, "cp": 15, "depth": 12, "best": "e2e4"},
            {"ply": 1, "cp": -60, "depth": 13},
            {"ply": 2, "cp": -44, "depth": 13},
            {"ply": 3, "mate": -1, "depth": 12, "best": "d8h4", "line": ["Qh4#"]},
            {"ply": 4, "mate": 0},
        ],
    }
    output = export_pgn(record, analysis)
    game = read_elsewhere(output)
    assert game.headers["Annotator"] == "Stockfish"
    nodes = [game, *game.mainline()]
    assert [node.eval().white().score() for node in nodes[:3]] == [15, -60, -44]
    assert nodes[1].eval_depth() == 13
    assert "Engine preferred e4." in nodes[1].comment
    assert nodes[3].eval().white().mate() == -1
    assert nodes[4].board().is_checkmate()
    assert nodes[4].eval().white().mate() == 0
    assert parse_pgn(output) == [dict(record, original=output)]
    assert "[%eval" not in export_pgn(record)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n  ; comment only\n",
        '[Result "*"]\n\n*',
        "1. e4 0-1 garbage",
        "1. e4 0-1 *",
        "1. e4 a0 e5 *",
        '[White "a\tb"]\n\n1. e4 *',
        '[Event "' + "a" * 256 + '"]\n\n1. e4 *',
        '[PlyCount "4"]\n\n1. e4 *',
        '[FEN "7k/8/8/8/8/8/8/7K w - - 0 1"]\n\n1. Kg2 *',
        "1. e4 1... e5 2. Qh4 *",
        "1. e4 (1. d4) e5 *",
        "1. e4 {oops e5 *",
        "1. e4 } *",
        "1. e4 0000 *",
        "1. e4 -- *",
        "1. e4+ *",
        "1. e4 Nxf6 *",
        "1. e4 e5",
        "1. e4 2... e5 *",
        "1. e4 1... *",
        "1. e4 1... 1... e5 *",
        "1. e4$256 *",
        "1. e4\x00e5 *",
        "1. f3 e5 2. g4 Qh4# 1-0",
        '[Result "1-0"]\n\n1. e4 *',
        '[Result "1-0"]\n\n1. e4 0-1',
        '[Result "won"]\n\n1. e4 1-0',
        '[Result "*"] [Result "*"]\n\n1. e4 *',
        '[Event "Bad]\n\n1. e4 *',
        '[Date "2026.02.29"]\n\n1. e4 *',
        '[Variant "Chess960"]\n\n1. e4 *',
        '[SetUp "1"]\n\n1. e4 *',
        f'[SetUp "0"] [FEN "{chess.STARTING_FEN}"]\n\n1. e4 *',
        '[FEN "8/8/8/8/8/8/8/8 w - - 0 1"]\n\n1. e4 *',
        '[FEN "8/8/8/8/8/8/8/8"]\n\n1. e4 *',
    ],
)
def test_rejects_unusable_input(text):
    with pytest.raises(ValueError):
        parse_pgn(text)


def test_no_partial_import_and_error_location():
    with pytest.raises(ValueError, match=r"Game 2, line 5"):
        parse_pgn('1. d4 *\n\n[Site "?"]\n\n1. e4 nonsense e5 *')


def test_bounded_import(monkeypatch):
    with pytest.raises(ValueError, match="2 MiB"):
        parse_pgn("é" * (notation.MAX_PGN_BYTES // 2 + 1))
    with pytest.raises(ValueError, match="games"):
        parse_pgn("1. e4 *\n" * (notation.MAX_GAMES + 1))
    monkeypatch.setattr(notation, "MAX_PLIES", 2)
    with pytest.raises(ValueError, match="Too many moves"):
        parse_pgn("1. e4 e5 2. Nf3 *")
    monkeypatch.setattr(notation, "MAX_TOTAL_PLIES", 2)
    with pytest.raises(ValueError, match="Too many moves"):
        parse_pgn("1. e4 *\n1. d4 d5 *")


@pytest.mark.parametrize(
    "overrides",
    [
        {"moves": []},
        {"white": "x" * 256},
        {"moves": ["e2e4", "0000"]},
        {"moves": ["e2e5"]},
        {"moves": ["e4"]},
        {"result": "1-0"},
        {"result": "0-1\n\n1. b4 *"},
        {"start_fen": "not a FEN"},
        {"start_fen": ""},
    ],
)
def test_export_rejects_bad_record(record, overrides):
    with pytest.raises(ValueError):
        export_pgn(dict(record, **overrides))


def test_fen_preserves_double_step_with_no_legal_capture():
    fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
    text = export_pgn({"start_fen": fen, "moves": ["c7c5"]})
    assert parse_pgn(text)[0]["start_fen"] == fen


@pytest.mark.parametrize(
    "positions",
    [
        [],
        [{"ply": 1}, {"ply": 0}],
        [{"ply": 0, "cp": 10, "mate": 3}, {"ply": 1}],
        [{"ply": 0, "best": "e2e5"}, {"ply": 1}],
        [{"ply": 0, "mate": "1] } * {"}, {"ply": 1}],
        [{"ply": 0}, {"ply": 1, "mate": 0}],
    ],
)
def test_rejects_misaligned_or_invalid_engine_annotations(positions):
    with pytest.raises(ValueError):
        export_pgn({"moves": ["e2e4"]}, {"engine": "Stockfish", "positions": positions})


def test_chessjs_separate_black_move_marker():
    original = '[SetUp "1"]\n[FEN "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"]\n\n7. ... dxe3 8. fxe3 *'
    game = parse_pgn(original)[0]
    assert game["moves"] == ["d4e3", "f2e3"]
    assert game["original"] == original
