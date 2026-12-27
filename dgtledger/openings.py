"""Offline opening labels for saved games. See data/openings.md for provenance."""

import logging
from functools import cache
from pathlib import Path

import chess

_DATA = Path(__file__).with_name("data") / "openings.tsv"


@cache
def _index() -> tuple[dict[str, tuple[str, str]], set[int]]:
    index = {}
    occupied = set()
    # EPD ranks run a to h. Convert pieces to 1 and runs of empty
    # squares to zeroes, then mirror each rank into chess.Board bit order.
    bits = str.maketrans(
        {"/": "", **dict.fromkeys("PNBRQKpnbrqk", "1"), **{str(i): "0" * i for i in range(1, 9)}}
    )
    try:
        with _DATA.open(encoding="utf-8") as rows:
            next(rows, None)
            for row in rows:
                epd, eco, name = row.rstrip("\n").split("\t")
                index[epd] = (eco, name)
                mask = int(epd.partition(" ")[0].translate(bits), 2)
                occupied.add(chess.flip_horizontal(mask))
    except (OSError, ValueError):
        logging.getLogger("dgtledger").warning("Opening labels unavailable. Check openings.tsv.")
        return {}, set()
    return index, occupied


def opening_labels():
    """Yield all available ECO codes and names for offline library search."""
    yield from _index()[0].values()


def opening(start_fen: str, moves: list[str]) -> dict | None:
    """Return the last named position of a standard game, with its one-based ply.

    EPD preserves the turn, castling rights and legal en passant opportunities.
    This lets different move orders reach the same opening without guessing from
    piece placement alone. The caller supplies the recorded UCI main line.
    """
    if start_fen != chess.STARTING_FEN or not moves:
        return None
    table, occupied = _index()
    board = chess.Board()
    found = None
    for ply, uci in enumerate(moves, 1):
        if not isinstance(uci, str):
            return None
        try:
            move = board.push_uci(uci)
        except ValueError:
            return None
        if not move or move.uci() != uci:
            return None
        # Full EPD construction dominates whole-library searches. Skip it only
        # when the occupied squares rule out every entry, even transpositions.
        if board.occupied not in occupied:
            continue
        match = table.get(board.epd(en_passant="legal"))
        if match:
            eco, name = match
            found = {"eco": eco, "name": name, "ply": ply}
    return found
