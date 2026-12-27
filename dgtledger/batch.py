"""Plain PGN for all confirmed scores on a played date or in the whole library."""

import datetime
import json
import re
import sqlite3
from contextlib import closing

from .notation import MAX_GAMES, MAX_PGN_BYTES, MAX_PLIES, MAX_TOTAL_PLIES, export_pgn
from .store import Store

# One SELECT on a separate connection sees a single committed snapshot, including
# the rows we count but omit. Leave engine data, imported source and times behind.
_SCORES = """
    SELECT id,
           CASE WHEN live = 0
                  AND json_extract(data, '$.source') IN ('board','bridge','correction','import')
                  AND json_extract(data, '$.draft') IS NULL
                  AND json_array_length(data, '$.moves') > 0
                THEN json_remove(data, '$.original', '$.times')
           END
      FROM games
     WHERE :date IS NULL OR replace(json_extract(data, '$.date'), '-', '.') = :date
     ORDER BY id
"""
_TOO_LARGE = (
    f"Export up to {MAX_GAMES} games, {MAX_TOTAL_PLIES:,} half-moves and 2 MiB. "
    "Choose a single date or export games individually."
)


def export_games(store: Store, date: str | None = None) -> tuple[str, int, int]:
    """Return PGN, included count and omitted count for the selected date or all dates.

    A closed score with result * is eligible. Separate copies and identical scores
    remain distinct. If nothing qualifies, return an empty string and the counts.
    Never return a partial file for an oversized or invalid selection.
    """
    if date is not None:
        if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}", date):
            raise ValueError("Choose an exact played date such as 2026.12.26.")
        try:
            datetime.date.fromisoformat(date.replace(".", "-"))
        except ValueError as exc:
            raise ValueError("Choose a valid calendar date.") from exc

    scores = []
    omitted = plies = size = 0
    with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True)) as db:
        for game_id, data in db.execute(_SCORES, {"date": date}):
            if data is None:
                omitted += 1
                continue
            game = json.loads(data)
            count = len(game["moves"])
            if count > MAX_PLIES:
                raise ValueError(f"Game {game_id} exceeds {MAX_PLIES:,} half-moves.")
            plies += count
            if len(scores) >= MAX_GAMES or plies > MAX_TOTAL_PLIES:
                raise ValueError(_TOO_LARGE)
            try:
                score = export_pgn(game)
            except ValueError as exc:
                raise ValueError(f"Check game {game_id} before exporting. {exc}") from exc
            size += len(score.encode("utf-8"))
            if size > MAX_PGN_BYTES:
                raise ValueError(_TOO_LARGE)
            scores.append(score)
    return "".join(scores), len(scores), omitted
