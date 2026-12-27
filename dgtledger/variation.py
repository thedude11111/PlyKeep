"""Explore a hypothetical continuation of a closed game without changing the score."""

import chess

from .reconcile import cells_for

MAX_VARIATION_PLIES = 32


def _move(board: chess.Board, uci: str) -> chess.Move:
    if board.is_game_over():
        raise ValueError("This position already ends the game.")
    if not isinstance(uci, str) or len(uci) not in (4, 5):
        raise ValueError("Choose a legal move in UCI notation.")
    try:
        move = board.parse_uci(uci)
    except ValueError:
        raise ValueError("That move is unavailable in this position.") from None
    # parse_uci also accepts null moves and Chess960-style castling aliases.
    if not move or move.uci() != uci:
        raise ValueError("Choose a legal move in standard UCI notation.")
    return move


def _position(board: chess.Board, san="", uci="") -> dict:
    return {"cells": cells_for(board), "fen": board.fen(), "san": san, "uci": uci}


def try_line(game: dict, ply: int, moves: list[str]) -> dict:
    """Replay the selected prefix and branch. The first returned position is the fork.

    The result describes the variation on the board. A resignation, agreed draw
    or unclaimed repetition in the recorded score leaves legal options to try.
    """
    if game.get("live") is not False or game.get("draft") is not None or not game.get("moves"):
        raise ValueError("Choose a finished, confirmed game.")
    if type(ply) is not int or not 0 <= ply <= len(game["moves"]):
        raise ValueError("Choose a position in this game.")
    if not isinstance(moves, list) or len(moves) > MAX_VARIATION_PLIES:
        raise ValueError(f"Use a list of up to {MAX_VARIATION_PLIES} half-moves.")

    board = chess.Board(game["start_fen"])
    if not board.is_valid():
        raise ValueError("The starting position is invalid.")
    # Only a complete move stack preserves automatic fivefold repetition.
    for uci in game["moves"][:ply]:
        board.push(_move(board, uci))
    fork = board.copy(stack=False)
    positions = [_position(board)]
    for uci in moves:
        san = board.san_and_push(_move(board, uci))
        positions.append(_position(board, san, uci))

    outcome = board.outcome()
    return {
        "positions": positions,
        "legal": [] if outcome else [move.uci() for move in board.legal_moves],
        "result": outcome.result() if outcome else "*",
        "termination": outcome.termination.name.lower() if outcome else None,
        "san": fork.variation_san(board.move_stack[ply:]),
    }
