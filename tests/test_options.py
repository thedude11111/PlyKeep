"""Reproduce physical targets independently with the python-chess text renderer."""

import chess
import pytest

from dgtledger.options import recovery_options


def play(line="", *, board=None):
    child = board.copy() if board else chess.Board()
    for san in line.split():
        child.push_san(san)
    return child


def physical(board):
    return "".join(str(board).split())


def exact(board, target):
    """Every suggestion is round-trippable, and the caller's state is untouched."""
    before = board.fen(en_passant="fen"), tuple(board.move_stack)
    answers = recovery_options(board, physical(target))
    assert before == (board.fen(en_passant="fen"), tuple(board.move_stack))
    assert len(answers) <= 8
    for option in answers:
        replay = board.copy()
        assert option["rollback"] in (0, 1)
        if option["rollback"]:
            replay.pop()
        assert len(option["moves"]) <= 2
        for uci, san in zip(option["moves"], option["san"], strict=True):
            assert not replay.is_game_over()
            assert replay.parse_san(san) == replay.parse_uci(uci) == replay.parse_san(uci)
            replay.push_uci(uci)
        assert replay.move_stack
        assert physical(replay) == physical(target)
    return answers


def test_interleaved_opening_placements_have_no_observed_one_ply_position():
    assert exact(chess.Board(), play("e4 e5")) == [
        {"rollback": 0, "moves": ["e2e4", "e7e5"], "san": ["e4", "e5"]}
    ]


def test_single_move_skips_rollback_then_replaying_same_ply():
    assert exact(play("e4"), play("e4 c5")) == [{"rollback": 0, "moves": ["c7c5"], "san": ["c5"]}]


def test_replace_one_slow_slide():
    assert exact(play("e3"), play("e4")) == [{"rollback": 1, "moves": ["e2e4"], "san": ["e4"]}]


def test_alternate_turns_fit_after_a_possible_slow_slide():
    # The exact same physical layout could now have either side to play.
    assert exact(play("e3"), play("e4 e5")) == [
        {"rollback": 0, "moves": ["e7e5", "e3e4"], "san": ["e5", "e4"]},
        {"rollback": 1, "moves": ["e2e4", "e7e5"], "san": ["e4", "e5"]},
    ]


def test_takeback_excludes_empty_game_and_current_board():
    assert exact(play("e4 e5"), play("e4")) == [{"rollback": 1, "moves": [], "san": []}]
    assert not exact(play("e4"), chess.Board())
    assert not exact(play("e4"), play("e4"))
    assert not exact(chess.Board(), play("e4 e5 Nf3"))


def test_ambiguous_en_passant_or_ordinary_capture():
    # d7-d5 e.p. and d7-d6 followed by a direct capture leave identical squares.
    answers = exact(play("e4 a6 e5"), play("e4 a6 e5 d5 exd6"))
    assert {tuple(item["moves"]) for item in answers} == {
        ("d7d5", "e5d6"),
        ("d7d6", "e5d6"),
    }
    assert all(not item["rollback"] for item in answers)


def test_ambiguous_promotion_followed_by_recapture():
    board = chess.Board("7r/P7/8/8/8/8/8/5K1k w - - 0 1")
    answers = exact(board, play("a8=Q+ Rxa8", board=board))
    assert {tuple(item["moves"]) for item in answers} == {
        (f"a7a8{piece}", "h8a8") for piece in "qrbn"
    }


def test_eight_ambiguous_promotions_fit_the_bound():
    # The middle rook can recapture on either side and restore an identical rook.
    board = chess.Board("rrr4k/1P6/8/8/8/8/8/7K w - - 0 1")
    answers = exact(board, play("bxa8=Q Rxa8", board=board))
    assert {tuple(item["moves"]) for item in answers} == {
        (f"b7{square}{piece}", f"b8{square}") for piece in "qrbn" for square in ["a8", "c8"]
    }


def test_destination_can_appear_unchanged_after_recapture():
    board = chess.Board("r6k/r7/8/8/8/8/8/R6K w - - 0 1")
    answers = exact(board, play("Rxa7 Rxa7", board=board))
    assert answers == [{"rollback": 0, "moves": ["a1a7", "a8a7"], "san": ["Rxa7", "Rxa7"]}]


def test_both_players_castle_with_eight_changed_squares():
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 12 10")
    assert exact(board, play("O-O O-O-O", board=board)) == [
        {"rollback": 0, "moves": ["e1g1", "e8c8"], "san": ["O-O", "O-O-O"]}
    ]


def test_can_reach_but_never_continue_after_mate():
    mate = play("f3 e5 g4 Qh4#")
    assert exact(play("f3 e5"), mate) == [
        {"rollback": 0, "moves": ["g2g4", "d8h4"], "san": ["g4", "Qh4#"]}
    ]
    assert not exact(mate, play("f3 e5 g4"))


def test_first_ply_fivefold_ends_the_game():
    board = play("Nf3 Nf6 Ng1 Ng8 " * 3 + "Nf3 Nf6 Ng1")
    drawn = play("Ng8", board=board)
    assert drawn.is_fivefold_repetition()
    assert exact(board, drawn)
    assert not exact(board, play("e4", board=drawn))


def test_first_ply_automatic_75_move_draw():
    board = chess.Board("r6k/8/8/8/8/8/8/R6K w - - 149 76")
    assert not exact(board, play("Ra2 Ra7", board=board))


@pytest.mark.parametrize("cells", [None, "", "." * 64, "." * 65, "!" * 64, " " * 64])
def test_invalid_or_partial_sensor_observation(cells):
    assert recovery_options(chess.Board(), cells) == []


def test_unsupported_or_invalid_source():
    target = physical(play("e4"))
    assert not recovery_options(chess.Board(chess960=True), target)
    assert not recovery_options(chess.Board.empty(), target)
