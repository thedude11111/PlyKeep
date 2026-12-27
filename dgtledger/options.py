"""Exact, bounded sensor recovery proposals for a person to confirm.

The physical board supplies only piece placement. A matching line is evidence
of a possible history, never permission to change the recorded game.
"""

from collections.abc import Iterator

import chess

from .reconcile import cells_for

_LIMIT = 8


def _changed(board: chess.Board, cells: str) -> int:
    return sum(
        chess.BB_SQUARES[chess.square_mirror(i)]
        for i, (actual, wanted) in enumerate(zip(cells_for(board), cells, strict=True))
        if actual != wanted
    )


def _lines(
    base: chess.Board, cells: str, omitted: chess.Move | None
) -> Iterator[tuple[chess.Move, ...]]:
    # A first move necessarily changes its source. Its destination can look
    # unchanged after a recapture by a piece identical to the captured one.
    changed = _changed(base, cells)
    if not changed and omitted is not None and base.move_stack:
        yield ()  # Pure takeback, without creating an empty game.
    if not 2 <= changed.bit_count() <= 8:
        return
    work = base.copy()  # Keep repetition history for automatic draws.
    for first in base.generate_legal_moves(from_mask=changed):
        if first == omitted:
            continue  # Replaying the discarded ply duplicates a no-rollback option.
        work.push(first)
        remaining = _changed(work, cells)
        if not remaining:
            yield (first,)
        elif 2 <= remaining.bit_count() <= 4 and not work.is_game_over():
            # Both endpoints must change on the final ply. Verify the complete
            # board too, including rook movement, en passant and promotions.
            for reply in work.generate_legal_moves(from_mask=remaining, to_mask=remaining):
                work.push(reply)
                if cells_for(work) == cells:
                    yield first, reply
                work.pop()
        work.pop()


def recovery_options(board: chess.Board, cells: str) -> list[dict]:
    """Suggest one or two plies, optionally replacing the last recorded ply.

    Input is standard chess with canonical a8..h1 sensor order. No match,
    malformed observations and more than eight possibilities yield no options.
    The caller must recheck the live position and revision on confirmation.
    """
    if not isinstance(cells, str) or len(cells) != 64:
        return []
    if board.chess960 or board.uci_variant != "chess" or not board.is_valid():
        return []
    base = board.copy()
    if base.is_game_over() or cells_for(base) == cells:
        return []
    options = []
    for rollback in (0, 1):
        if rollback and not base.move_stack:
            break
        omitted = base.pop() if rollback else None
        if rollback and base.is_game_over():
            break
        for line in _lines(base, cells, omitted):
            if len(options) == _LIMIT:
                return []  # A partial list could conceal another explanation.
            replay = base.copy(stack=False)
            options.append(
                {
                    "rollback": rollback,
                    "moves": [move.uci() for move in line],
                    "san": [replay.san_and_push(move) for move in line],
                }
            )
    return options
