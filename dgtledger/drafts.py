"""Keep possible continuations separate from the human-confirmed score.

A full snapshot can arrive after two moves. Later replies sometimes distinguish
the histories. Even a unique reconstruction is a draft until a person accepts it.
"""

from datetime import datetime

import chess

from .notation import MAX_PLIES
from .options import recovery_options
from .reconcile import cells_for, classify
from .store import utc

MAX_SUFFIX = 256


def replay(prefix, choice):
    board = prefix.copy()
    rollback = choice["rollback"]
    moves = choice["moves"]
    if (
        type(rollback) is not int
        or rollback not in (0, 1)
        or rollback > len(board.move_stack)
        or not isinstance(moves, list)
        or not 1 <= len(moves) <= MAX_SUFFIX
        or len(board.move_stack) - rollback + len(moves) > MAX_PLIES
    ):
        raise ValueError("Invalid recovery line")
    if rollback:
        board.pop()
    san = []
    for token in moves:
        if not isinstance(token, str) or len(token) not in (4, 5):
            raise ValueError("Invalid recovery move")
        if board.is_game_over():
            raise ValueError("Recovery continued after the game ended")
        m = board.parse_uci(token)
        if not m or m.uci() != token:
            raise ValueError("Invalid recovery move")
        san.append(board.san_and_push(m))
    return board, san


def choices_for(prefix, draft):
    options = []
    if (
        not isinstance(draft, dict)
        or not isinstance(draft.get("paths"), list)
        or not 1 <= len(draft["paths"]) <= 8
        or type(draft.get("rotated")) is not bool
        or type(draft.get("observations")) is not int
        or draft["observations"] < 1
        or not isinstance(draft.get("started"), str)
        or datetime.fromisoformat(draft["started"]).tzinfo is None
        or draft.get("reported_result", "*") not in ("*", "1-0", "0-1", "1/2-1/2")
    ):
        raise ValueError("Invalid recovery choices")
    for path in draft["paths"]:
        if not isinstance(path, dict) or set(path) != {"rollback", "moves"}:
            raise ValueError("Invalid recovery line")
        b, san = replay(prefix, path)
        if cells_for(b) != draft["cells"]:
            raise ValueError("Recovered line does not match the observed position")
        options.append(
            {
                **path,
                "san": san,
                "next": "White" if b.turn else "Black",
                "outcome": b.result(),
                "line": [m.uci() for m in b.move_stack],
            }
        )
    return options


def extend(prefix, cells, prior, rotated, pending=None):
    """Retain distinct histories through new observations, including another gap."""
    if prior is None:
        paths = [
            {"rollback": p["rollback"], "moves": p["moves"]}
            for p in recovery_options(prefix, cells)
            if p["moves"] and len(prefix.move_stack) - p["rollback"] + len(p["moves"]) <= MAX_PLIES
        ]
        if pending and len(prefix.move_stack) + 3 <= MAX_PLIES:
            # A provisional piece may have slid farther or been played before
            # two replies overlapped. Keep both kinds of explanation.
            witness = prefix.copy()
            witness.push_uci(pending)
            for option in recovery_options(witness, cells):
                if option["rollback"] == 0 and len(option["moves"]) == 2:
                    paths.append({"rollback": 0, "moves": [pending, *option["moves"]]})
        if not paths or len(paths) > 8:
            return None
        return {
            "cells": cells,
            "paths": paths,
            "observations": 1,
            "rotated": rotated,
            "started": utc(),
        }
    if cells == prior["cells"]:
        return prior
    paths = []
    for path in prior["paths"]:
        moves = path["moves"]
        b, _ = replay(prefix, path)
        if b.is_game_over() or len(moves) >= MAX_SUFFIX or len(b.move_stack) >= MAX_PLIES:
            continue
        match = classify(b, cells)
        if match.kind in ("move", "castle_pending"):
            paths.append({**path, "moves": [*moves, match.uci]})
        elif match.kind == "unresolved" and moves:
            # A rook moved first while castling. Do not lose the whole draft.
            before = b.copy()
            rook = before.pop()
            if before.piece_type_at(rook.from_square) == chess.ROOK:
                replacement = classify(before, cells)
                if replacement.kind == "move" and before.is_castling(
                    chess.Move.from_uci(replacement.uci)
                ):
                    paths.append({**path, "moves": [*moves[:-1], replacement.uci]})
                    continue
            if len(moves) <= MAX_SUFFIX - 2 and len(b.move_stack) <= MAX_PLIES - 2:
                for option in recovery_options(b, cells):
                    if option["rollback"] == 0 and len(option["moves"]) == 2:
                        paths.append({**path, "moves": [*moves, *option["moves"]]})
                        if len(paths) > 8:
                            return prior
    if not paths or len(paths) > 8:
        return prior
    return {**prior, "cells": cells, "paths": paths, "observations": prior["observations"] + 1}
