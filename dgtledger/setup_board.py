"""Show a near-complete starting arrangement without arming the recorder."""

import chess

from .reconcile import cells_for, orient

_START = cells_for(chess.Board())


def _name(symbol: str) -> str:
    if symbol == ".":
        return "empty"
    piece = chess.Piece.from_symbol(symbol)
    color = "White" if piece.color else "Black"
    return f"{color} {chess.piece_name(piece.piece_type)}"


def setup_hint(cells: str | None, rotated: bool = False) -> dict | None:
    """Compare Recorder.state() cells and rotation to a new game's setup.

    Only call during the setup phase. The previous game's rotation can still be
    in effect. Return White-oriented display cells and square names, leaving
    the recorder's original reading available for resuming an existing game.
    """
    if cells is None:
        return None
    raw = orient(cells, rotated)
    # Opposite starting positions differ on 32 squares. Within six squares
    # of one, the other cannot also qualify.
    for reverse, layout in ((False, raw), (True, raw[::-1])):
        changed = [i for i, symbol in enumerate(layout) if symbol != _START[i]]
        if 1 <= len(changed) <= 6:
            # A vacancy plus a piece in play could be an opening in progress.
            # A knight may even have captured on an opponent's home rank.
            black, middle, white = layout[:16], layout[16:48], layout[48:]
            if "." in black + white and (
                middle.strip(".") or not black.islower() or not white.isupper()
            ):
                return None
            return {
                "cells": layout,
                "rotated": reverse,
                "differences": [
                    {
                        "square": chess.square_name(chess.square_mirror(i)),
                        "expected": _name(_START[i]),
                        "actual": _name(layout[i]),
                    }
                    for i in changed
                ],
            }
    return None
