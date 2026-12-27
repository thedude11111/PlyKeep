"""Explicit review and recovery of separately framed games in a LiveChess file."""

import hashlib
import re

from .library import _save_import
from .notation import (
    _CONTROLS,
    _GAP,
    _HEADER,
    _RESULTS,
    _TOKEN,
    MAX_GAMES,
    MAX_PGN_BYTES,
    MAX_PLIES,
    MAX_TOTAL_PLIES,
    parse_pgn,
)

_FRAMING = (
    "Cannot safely separate these games. Each needs a leading Event tag on its own "
    "line, balanced comments and a final result marker."
)
_END_OF_LINE = re.compile(r"[ \t]*(?:[\r\n]|\Z)")
_LIVECHESS = re.compile(r"0\.1;DGT LiveChess/[0-9]+\.[0-9]+(?:\.[0-9]+)?")


def _require_own_line(text, header, previous):
    at = header.start()
    margin = max(text.rfind("\n", previous, at), text.rfind("\r", previous, at)) + 1
    if text[margin:at].strip(" \t\ufeff") or not _END_OF_LINE.match(text, header.end()):
        raise ValueError(_FRAMING)


def _boundaries(text):
    """Scan the same tokens as the strict parser, without assuming legal moves.

    Only split after a top-level result followed by a new Event line. A header
    lookalike in a brace/line comment is part of that token. A header inside a
    variation or an unterminated game makes the whole operation ambiguous.
    """
    starts = []
    at = int(text.startswith("\ufeff"))
    body = done = False
    depth = plies = total = 0
    line = 1
    previous = 0
    preamble = None
    while (at := _GAP.match(text, at).end()) < len(text):
        if header := _HEADER.match(text, at):
            if header[1] == "ePGN" and (not starts or done):
                # LiveChess may emit a file header once or repeat it before
                # every Event. Keep each copy with the game that follows it.
                if preamble is not None or not _LIVECHESS.fullmatch(header[2]):
                    raise ValueError(_FRAMING)
                _require_own_line(text, header, previous)
                preamble = at
            elif header[1] == "Event":
                if starts and not done:
                    raise ValueError(_FRAMING)
                _require_own_line(text, header, previous)
                if len(starts) >= MAX_GAMES:
                    raise ValueError(f"Import at most {MAX_GAMES} games at once")
                line += text.count("\n", previous, at) + text.count("\r", previous, at)
                line -= text.count("\r\n", previous, at)
                starts.append((preamble if preamble is not None else at, line))
                previous = at
                preamble = None
                plies = 0
                body = done = False
            elif not starts or body:
                raise ValueError(_FRAMING)
            at = header.end()
            continue
        if not starts or done:
            raise ValueError(_FRAMING)
        body = True
        if text[at] in "()":
            depth += 1 if text[at] == "(" else -1
            if depth < 0:
                raise ValueError(_FRAMING)
            at += 1
            continue
        token = _TOKEN.match(text, at)
        if not token:
            raise ValueError(_FRAMING)
        if token.lastgroup == "word":
            if token[0] in _RESULTS:
                done = not depth
            else:
                plies += 1
                total += 1
                if plies > MAX_PLIES or total > MAX_TOTAL_PLIES:
                    raise ValueError("Too many moves in this game or file")
        at = token.end()
    if len(starts) < 2 or not done or depth or preamble is not None:
        raise ValueError(_FRAMING)
    return starts


def _review(text):
    if len(text) > MAX_PGN_BYTES or len(text.encode("utf-8")) > MAX_PGN_BYTES:
        raise ValueError("PGN file exceeds 2 MiB")
    if _CONTROLS.search(text):
        raise ValueError("PGN contains a control character")
    starts = _boundaries(text)
    accepted = []
    rejected = []
    for index, (start, line) in enumerate(starts):
        if index == 0:
            start = 0  # Retain a leading BOM and any preamble in the original game.
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        try:
            games = parse_pgn(text[start:end])
        except ValueError as exc:
            error = re.sub(r"^Game 1, line \d+: ", "", str(exc))[:240]
            rejected.append({"index": index + 1, "line": line, "error": error})
            continue
        if len(games) != 1:
            raise ValueError(_FRAMING)
        accepted.append((index, games[0]))
    report = {
        "digest": hashlib.sha256(text.encode()).hexdigest(),
        "total": len(starts),
        "valid": [index + 1 for index, _ in accepted],
        "rejected": rejected,
    }
    return report, accepted


def preview_pgn(text):
    """Return one-based game ordinals and Event line numbers. No database access."""
    return _review(text)[0]


def import_valid(store, text, digest):
    """Recheck the reviewed source and import accepted games together or none."""
    report, accepted = _review(text)
    if report["digest"] != digest:
        raise ValueError("The PGN changed. Review the file again before importing.")
    if not accepted:
        raise ValueError("No valid games to save.")
    saved = _save_import(store, report["digest"], accepted)
    return {**saved, "rejected": report["rejected"]}
