"""Match a settled, white-oriented DGT layout to a standard chess game.

Only the piece placement is observable. The game retains turn, castling rights,
en passant and history. Timing and confirmation belong to the recorder.
"""

from dataclasses import dataclass, field
from typing import Literal

import chess

_SYMBOLS = frozenset(".PRNBKQprnbkq")


@dataclass(slots=True)
class Match:
    """A proposal. A takeback refers to the nearest matching earlier placement."""

    kind: Literal["same", "move", "castle_pending", "takeback", "reset", "unresolved"]
    uci: str | None = None
    plies: int = 0
    differences: list[str] = field(default_factory=list)


def cells_for(board: chess.Board) -> str:
    """Return 64 piece symbols and dots in DGT order (a8 through h1)."""
    cells = ["."] * 64
    for square, piece in board.piece_map().items():
        cells[chess.square_mirror(square)] = piece.symbol()
    return "".join(cells)


def _validate(cells: str) -> None:
    if not isinstance(cells, str) or len(cells) != 64 or not _SYMBOLS.issuperset(cells):
        raise ValueError("Expected 64 DGT piece symbols or dots")


def orient(cells: str, rotated: bool) -> str:
    """Rotate the physical layout 180 degrees if required, preserving piece colors."""
    _validate(cells)
    return cells[::-1] if rotated else cells


_START = cells_for(chess.Board())
_ROOK_TO_CASTLE = {
    chess.Move.from_uci(rook): chess.Move.from_uci(king)
    for rook, king in (
        ("h1f1", "e1g1"),
        ("a1d1", "e1c1"),
        ("h8f8", "e8g8"),
        ("a8d8", "e8c8"),
    )
}


def towards_start(before: str, cells: str) -> bool:
    """Every settled change removes a displaced piece or restores a home square.

    A lift alone is compatible with packing up but does not prove it. Once a
    square is correct, disturbing it again breaks the sequence. A captured
    piece may come straight from off the board. Both layouts are oriented.
    """
    return all(
        old == new or (old != home and new in (".", home))
        for old, new, home in zip(before, cells, _START, strict=True)
    )


def classify(board: chess.Board, cells: str) -> Match:
    """Propose a single legal move or a recovery action without altering the game.

    A legal move takes precedence over any repeated placement, even the starting
    one. For castle_pending, uci gives the legal rook move the caller can confirm
    if the king stays put. Otherwise wait and classify the completed castle.
    """
    if board.chess960:
        raise ValueError("Only standard chess is supported")
    _validate(cells)
    current = cells_for(board)
    if current == cells:
        return Match("same")

    squares = [chess.square_mirror(i) for i, symbol in enumerate(cells) if symbol != current[i]]
    differences = [chess.square_name(square) for square in squares]

    # A move always changes its endpoints. En passant changes one more square,
    # castling two more. Restrict the generator before copying any game state.
    if 2 <= len(squares) <= 4:
        changed = sum(chess.BB_SQUARES[square] for square in squares)
        for move in board.generate_legal_moves(from_mask=changed, to_mask=changed):
            after = board.copy(stack=False)
            after.push(move)
            if cells_for(after) == cells:
                castle = _ROOK_TO_CASTLE.get(move)
                if castle is not None and castle in board.generate_castling_moves():
                    return Match("castle_pending", move.uci(), differences=differences)
                return Match("move", move.uci(), differences=differences)

    if cells == _START:
        return Match("reset", differences=differences)

    if board.move_stack:
        occupied = sum(
            chess.BB_SQUARES[chess.square_mirror(i)]
            for i, symbol in enumerate(cells)
            if symbol != "."
        )
        prior = board.copy()
        for plies in range(1, len(board.move_stack) + 1):
            prior.pop()
            if prior.occupied == occupied and cells_for(prior) == cells:
                return Match("takeback", plies=plies, differences=differences)

    return Match("unresolved", differences=differences)
