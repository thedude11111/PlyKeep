"""Disposable standard-chess positions. No USB device or engine is required."""

import chess
import pytest

from dgtledger.reconcile import Match, cells_for, classify, orient

START = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"
E4 = "rnbqkbnrpppppppp" + "." * 20 + "P...........PPPP.PPPRNBQKBNR"
CASTLES = "r3k2r/8/8/8/8/8/8/R3K2R"


def play(moves: str) -> chess.Board:
    board = chess.Board()
    for san in moves.split():
        board.push_san(san)
    return board


def physical(board: chess.Board) -> str:
    """Use python-chess's ASCII renderer as an independent source of observations."""
    return "".join(str(board).split())


def after(board: chess.Board, uci: str) -> str:
    child = board.copy()
    child.push_uci(uci)
    return physical(child)


def test_dgt_order_and_black_at_bottom():
    assert cells_for(chess.Board()) == START
    assert cells_for(play("e4")) == E4
    black_bottom = "RNBKQBNRPPP.PPPP" + "." * 11 + "P" + "." * 20 + "pppppppprnbkqbnr"
    assert orient(black_bottom, True) == E4
    assert orient(black_bottom, False) == black_bottom


@pytest.mark.parametrize("invalid", [None, "", "." * 63, "." * 65, "." * 63 + "?", " " * 64])
def test_invalid_observation_rejected(invalid):
    with pytest.raises(ValueError, match="64"):
        classify(chess.Board(), invalid)
    with pytest.raises(ValueError, match="64"):
        orient(invalid, False)


def test_standard_chess_only():
    with pytest.raises(ValueError, match="standard chess"):
        classify(chess.Board(chess960=True), START)


def test_duplicate_and_move_with_physical_square_names():
    board = chess.Board()
    assert classify(board, START) == Match("same")
    assert classify(board, E4) == Match("move", "e2e4", differences=["e4", "e2"])
    assert classify(play("e4"), E4) == Match("same")


def test_lift_replace_and_capture_when_destination_was_never_empty():
    board = play("e4 d5")
    lifted = board.copy()
    lifted.remove_piece_at(chess.E4)
    assert classify(board, physical(lifted)) == Match("unresolved", differences=["e4"])
    assert classify(board, physical(board)) == Match("same")
    assert classify(board, after(board, "e4d5")) == Match("move", "e4d5", differences=["d5", "e4"])


def test_en_passant_requires_the_captured_piece_to_be_removed():
    board = play("e4 a6 e5 d5")
    incomplete = board.copy()
    incomplete.set_piece_at(chess.D6, incomplete.remove_piece_at(chess.E5))
    assert classify(board, physical(incomplete)).kind == "unresolved"
    assert classify(board, after(board, "e5d6")) == Match(
        "move", "e5d6", differences=["d6", "d5", "e5"]
    )


def test_en_passant_exposing_king_cannot_be_recorded():
    board = chess.Board("k7/8/8/r4pPK/8/8/8/8 w - f6 0 1")
    illegal = chess.Board("k7/8/5P2/r6K/8/8/8/8 b - - 0 1")
    assert classify(board, physical(illegal)).kind == "unresolved"


@pytest.mark.parametrize("uci", ["a7a8q", "a7a8r", "a7b8b", "a7b8n"])
def test_promotion_observes_the_actual_piece(uci):
    board = chess.Board("1r2k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    assert classify(board, after(board, uci)) == Match("move", uci, differences=[uci[2:4], "a7"])
    pawn_on_last_rank = chess.Board("Pr2k3/8/8/8/8/8/8/4K3 b - - 0 1")
    assert classify(board, physical(pawn_on_last_rank)).kind == "unresolved"


@pytest.mark.parametrize(
    "side,rook,castle",
    [
        ("w", "h1f1", "e1g1"),
        ("w", "a1d1", "e1c1"),
        ("b", "h8f8", "e8g8"),
        ("b", "a8d8", "e8c8"),
    ],
)
def test_rook_first_castle_requires_confirmation_if_king_stays_put(side, rook, castle):
    board = chess.Board(f"{CASTLES} {side} KQkq - 0 1")
    pending = classify(board, after(board, rook))
    assert (pending.kind, pending.uci) == ("castle_pending", rook)
    assert set(pending.differences) == {rook[:2], rook[2:]}
    complete = classify(board, after(board, castle))
    assert (complete.kind, complete.uci) == ("move", castle)
    assert set(complete.differences) == {castle[:2], castle[2:], rook[:2], rook[2:]}


def test_king_first_castle_waits_for_rook():
    board = chess.Board(f"{CASTLES} w KQkq - 0 1")
    partial = chess.Board("r3k2r/8/8/8/8/8/8/R5KR b kq - 1 1")
    assert classify(board, physical(partial)).kind == "unresolved"


@pytest.mark.parametrize(
    "fen",
    [
        f"{CASTLES} w - - 0 1",  # No rights.
        "4kr2/8/8/8/8/8/8/4K2R w K - 0 1",  # f1 is attacked.
    ],
)
def test_ordinary_rook_move_when_castling_illegal(fen):
    board = chess.Board(fen)
    assert classify(board, after(board, "h1f1")) == Match("move", "h1f1", differences=["f1", "h1"])


def test_repetition_has_priority_over_reset_and_takeback():
    board = play("Nf3 Nf6 Ng1")
    assert classify(board, START) == Match("move", "f6g8", differences=["g8", "f6"])
    board.push_san("Ng8")
    assert classify(board, physical(play("Nf3"))).uci == "g1f3"


def test_takeback_chooses_nearest_matching_placement_without_mutating_game():
    board = play("e4 Nf6 Nf3 Ng8 Ng1 Nf6 d4")
    saved = board.fen(), list(board.move_stack)
    proposal = classify(board, E4)
    assert proposal.kind == "takeback" and proposal.plies == 2 and proposal.uci is None
    assert classify(board, physical(play("e4 Nf6"))).plies == 1
    assert classify(board, START).kind == "reset"
    assert (board.fen(), board.move_stack) == saved


def test_history_uses_piece_identity_even_when_occupancy_is_unchanged():
    board = chess.Board("4k1n1/8/8/8/8/8/8/R2QK3 w - - 0 1")
    target = physical(board)
    original_occupancy = board.occupied
    # Return to the same occupied squares with White's rook and queen swapped.
    for san in ["Ra4", "Nf6", "Qa1", "Ng8", "Rd4", "Nf6", "Rd1", "Ng8"]:
        board.push_san(san)
    assert board.occupied == original_occupancy
    board.push_san("Qa2")
    assert classify(board, target).plies == 9


def test_no_guess_after_gap_or_wrong_turn():
    board = chess.Board()
    assert classify(board, physical(play("e4 e5"))).kind == "unresolved"
    black_to_move = chess.Board()
    black_to_move.turn = chess.BLACK
    assert classify(black_to_move, E4).kind == "unresolved"
    assert classify(board, "." * 64).kind == "unresolved"


def test_replay_full_game_and_preserve_state_on_each_classification():
    # In the Opera Game 12...Rd8 could also be the first half of 12...O-O-O.
    board = chess.Board()
    opera_game = (
        "e4 e5 Nf3 d6 d4 Bg4 dxe5 Bxf3 Qxf3 dxe5 Bc4 Nf6 Qb3 Qe7 Nc3 c6 "
        "Bg5 b5 Nxb5 cxb5 Bxb5+ Nbd7 O-O-O Rd8 Rxd7 Rxd7 Rd1 Qe6 Bxd7+ Nxd7 "
        "Qb8+ Nxb8 Rd8#"
    )
    for san in opera_game.split():
        move = board.parse_san(san)
        saved = board.fen(), list(board.move_stack)
        proposal = classify(board, after(board, move.uci()))
        if san == "Rd8":
            assert board.parse_san("O-O-O").uci() == "e8c8"
            assert (proposal.kind, proposal.uci) == ("castle_pending", "a8d8")
        else:
            assert (proposal.kind, proposal.uci) == ("move", move.uci())
        assert (board.fen(), board.move_stack) == saved
        board.push(move)
    assert board.is_checkmate()
