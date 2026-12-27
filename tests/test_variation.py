"""Post-game variation replay, with no engine, device or database."""

from copy import deepcopy

import chess
import pytest

from dgtledger.variation import try_line


def saved(moves="e2e4 e7e5 g1f3 b8c6", fen=chess.STARTING_FEN):
    return {"live": False, "start_fen": fen, "moves": moves.split(), "result": "1/2-1/2"}


def test_fork_keeps_the_original_score_and_players_result_separate():
    game = saved()
    game["annotations"] = {"1": {"text": "Try the Sicilian", "starred": True}}
    original = deepcopy(game)
    line = ["c7c5", "g1f3"]
    view = try_line(game, 1, line)
    assert game == original and line == ["c7c5", "g1f3"]
    assert view["san"] == "1...c5 2. Nf3"
    assert view["result"] == "*" and view["termination"] is None
    steps = view["positions"]
    assert [s["san"] for s in steps] == ["", "c5", "Nf3"]
    assert [s["uci"] for s in steps] == ["", "c7c5", "g1f3"]
    assert steps[0]["cells"] == ("rnbqkbnrpppppppp....................P...........PPPP.PPPRNBQKBNR")
    assert steps[-1]["fen"] == "rnbqkbnr/pp1ppppp/8/2p5/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"
    assert "d7d6" in view["legal"] and "c7c5" not in view["legal"]
    assert try_line(game, 4, [])["legal"]  # A manually agreed draw can still be explored.


def test_empty_line_and_inclusive_limit():
    game = saved()
    empty = try_line(game, 0, [])
    assert empty["san"] == "" and len(empty["positions"]) == 1 and len(empty["legal"]) == 20
    line = saved(
        "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5a4 g8f6 e1g1 f8e7 f1e1 b7b5 a4b3 d7d6 c2c3 e8g8 "
        "h2h3 c6b8 d2d4 b8d7 c3c4 c7c6 b1c3 c8b7 a2a3 f8e8 b3a2 e7f8 b2b4 d8c7 c1b2 h7h6"
    )["moves"]
    view = try_line(game, 0, line)
    assert len(view["positions"]) == 33 and "d4d5" in view["legal"]
    with pytest.raises(ValueError, match="32"):
        try_line(game, 0, [*line, "d4d5"])


def test_custom_black_position_castling_uses_standard_uci():
    game = saved("e8e7", "4k2r/8/8/8/8/8/8/4K3 b k - 0 35")
    assert "e8g8" in try_line(game, 0, [])["legal"]
    view = try_line(game, 0, ["e8g8", "e1e2"])
    assert view["san"] == "35...O-O 36. Ke2"
    assert view["positions"][-1]["fen"] == "5rk1/8/8/8/8/8/4K3/8 b - - 2 36"
    with pytest.raises(ValueError):
        try_line(game, 0, ["e8h8"])


def test_en_passant_from_recorded_moves_and_illegal_discovered_check():
    game = saved("e2e4 a7a6 e4e5 d7d5")
    assert "e5d6" in try_line(game, 4, [])["legal"]
    assert try_line(game, 4, ["e5d6", "c7d6"])["san"] == "3. exd6 cxd6"
    pinned = saved("a4a5", "8/8/8/8/k2Pp2R/8/8/4K3 b - d3 0 1")
    assert "e4d3" not in try_line(pinned, 0, [])["legal"]
    with pytest.raises(ValueError):
        try_line(pinned, 0, ["e4d3"])


def test_promotion_options_and_instant_draw_by_underpromotion():
    game = saved("e1d2", "7k/P7/8/8/8/8/8/4K3 w - - 0 46")
    moves = try_line(game, 0, [])["legal"]
    assert {s for s in moves if s.startswith("a7")} == {"a7a8q", "a7a8r", "a7a8b", "a7a8n"}
    assert try_line(game, 0, ["a7a8r"])["san"] == "46. a8=R+"
    knight = try_line(game, 0, ["a7a8n"])
    assert knight["san"] == "46. a8=N"
    assert knight["termination"] == "insufficient_material" and knight["legal"] == []
    for bad in ("a7a8", "a7a8K", "a7a8p", "a7a8Q"):
        with pytest.raises(ValueError):
            try_line(game, 0, [bad])


def test_claimable_draw_and_automatic_repetition_across_fork():
    repeat = "g1f3 g8f6 f3g1 f6g8"
    game = saved(" ".join([repeat] * 4))
    assert try_line(game, 8, [])["result"] == "*"
    for fork in (8, 11, 16):
        view = try_line(game, fork, game["moves"][fork:])
        assert view["termination"] == "fivefold_repetition"
        assert view["result"] == "1/2-1/2" and view["legal"] == []
    with pytest.raises(ValueError):
        try_line(game, 16, ["e2e4"])


@pytest.mark.parametrize(
    ("fen", "move", "reason", "result"),
    [
        ("7k/8/5KQ1/8/8/8/8/8 w - - 0 1", "g6g7", "checkmate", "1-0"),
        ("7k/8/5KQ1/8/8/8/8/8 w - - 0 1", "g6f7", "stalemate", "1/2-1/2"),
        ("7k/8/8/8/8/8/8/R3K3 w - - 149 83", "a1a8", "seventyfive_moves", "1/2-1/2"),
    ],
)
def test_terminal_position_ends_branch(fen, move, reason, result):
    game = saved(move, fen)
    view = try_line(game, 0, [move])
    assert view["result"] == result and view["termination"] == reason
    assert view["legal"] == []
    with pytest.raises(ValueError, match="ends the game"):
        try_line(game, 0, [move, "h8g7"])


@pytest.mark.parametrize("ply", [-1, 5, 1.0, False, None, "1"])
def test_strict_mainline_index(ply):
    with pytest.raises(ValueError):
        try_line(saved(), ply, [])


@pytest.mark.parametrize("moves", [None, "e2e4", [0], ["0000"], ["e4"], ["P@e4"], ["e2e5"]])
def test_only_lists_of_exact_legal_uci(moves):
    with pytest.raises(ValueError):
        try_line(saved(), 0, moves)


@pytest.mark.parametrize("override", [{"live": True}, {"draft": {"paths": []}}, {"moves": []}])
def test_refuse_active_or_unconfirmed_scores(override):
    with pytest.raises(ValueError, match="confirmed"):
        try_line(saved() | override, 0, [])


def test_reject_a_broken_mainline_or_start_before_exploration():
    with pytest.raises(ValueError):
        try_line(saved("e2e4 0000"), 2, [])
    with pytest.raises(ValueError):
        try_line(saved(fen="8/8/8/8/8/8/8/8 w - - 0 1"), 0, [])
