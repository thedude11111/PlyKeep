"""Search complete local game archives without holding the capture lock."""

import json
import sqlite3
import unicodedata
from contextlib import closing
from functools import cache, lru_cache

from .openings import opening, opening_labels
from .reconcile import cells_for
from .recorder import board_for

_SOURCES = {
    "board": "USB",
    "bridge": "Wireless",
    "import": "Imported",
    "correction": "Corrected",
    "sample": "Example",
}
_RESULTS = {"*": "Open result", "1/2-1/2": "½–½", "1-0": "1–0", "0-1": "0–1"}

# One ordered read sees a consistent snapshot of metadata, moves and draft cells.
# Leave raw PGN, engine data, timestamps and alternative moves in SQLite.
_CARDS = """
    SELECT id,uid,live,analysis IS NOT NULL AS analysed,
           json_extract(data,'$.white') AS white, json_extract(data,'$.black') AS black,
           json_extract(data,'$.event') AS event, json_extract(data,'$.date') AS date,
           json_extract(data,'$.result') AS result, json_extract(data,'$.source') AS source,
           json_extract(data,'$.termination') AS termination,
           json_extract(data,'$.flags') AS flags, json_array_length(data,'$.moves') AS plies,
           json_extract(data,'$.revision') AS revision, json_extract(data,'$.start_fen') AS fen,
           json_extract(data,'$.moves') AS moves, json_extract(data,'$.draft.cells') AS draft,
           CASE WHEN :search THEN json_extract(data,'$.notes') END AS notes,
           CASE WHEN :search THEN json_extract(data,'$.annotations') END AS annotations
      FROM games
     WHERE id <= :last_id
       AND CASE :by
             WHEN '' THEN 1
             WHEN 'analysed' THEN analysis IS NOT NULL
             WHEN 'flagged' THEN json_array_length(data,'$.flags') > 0
                                  OR json_extract(data,'$.draft') IS NOT NULL
             WHEN 'reset' THEN live=0 AND json_extract(data,'$.termination')='pieces reset'
             WHEN 'completed' THEN live=0 AND json_extract(data,'$.source')!='sample'
                                   AND json_extract(data,'$.result') IN ('1-0','0-1','1/2-1/2')
                                   AND json_array_length(data,'$.moves') > 0
                                   AND json_array_length(data,'$.flags')=0
                                   AND json_extract(data,'$.draft') IS NULL
             ELSE json_extract(data,'$.source') = :by
           END
     ORDER BY id DESC
"""


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


@cache
def _labels():
    return tuple(_fold(f"{eco} · {name}") for eco, name in opening_labels())


# Key both caches by the actual position and history. A live game can change
# under the same id, and ids repeat across different ledgers.
@lru_cache(maxsize=2048)
def _label(fen, moves):
    match = opening(fen, json.loads(moves))
    return f"{match['eco']} · {match['name']}" if match else ""


@lru_cache(maxsize=512)
def _cells(fen, moves):
    return cells_for(board_for({"start_fen": fen, "moves": json.loads(moves)}))


def _matches(row, needle):
    date = row["date"]
    source = row["source"]
    result = row["result"]
    fields = (
        f"{row['white']} {row['black']}",
        row["event"],
        date.replace("-", "."),
        date.replace(".", "-"),
        "Undated" if date.startswith("?") else "",
        source,
        _SOURCES.get(source, ""),
        "Board reset" if row["termination"] == "pieces reset" else "",
        "No result" if row["termination"] == "pieces reset" and result == "*" else "",
        result,
        _RESULTS.get(result, ""),
        row["notes"] or "",
    )
    if any(needle in _fold(field) for field in fields):
        return True
    return bool(row["annotations"]) and any(
        needle in _fold(note["text"]) for note in json.loads(row["annotations"]).values()
    )


def rows_for(store, *, before=None, limit=100, query="", by=""):
    """Return one descending page. Use its last id for the next page's before."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Choose a page size from 1 to 500.")
    if before is not None and (type(before) is not int or not 0 < before < 2**63):
        raise ValueError("Invalid page cursor.")
    if not isinstance(query, str) or len(query) > 120:
        raise ValueError("Search with at most 120 characters.")
    if by not in ("", "analysed", "flagged", "reset", "completed", *_SOURCES):
        raise ValueError("Unknown game filter.")
    needle = _fold(query.strip())
    # A search for a player or date usually cannot match any opening. Skip
    # replaying every game in the archive for such queries.
    search_openings = needle and any(needle in label for label in _labels())
    params = {"last_id": (before or 2**63) - 1, "by": by, "search": bool(needle)}
    results = []
    with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute(_CARDS, params):
            fen, moves = row["fen"], row["moves"]
            if (
                needle
                and not _matches(row, needle)
                and (row["live"] or not search_openings or needle not in _fold(_label(fen, moves)))
            ):
                continue
            card = dict(row)
            for key in ("fen", "moves", "notes", "draft", "annotations"):
                del card[key]
            card["flags"] = json.loads(row["flags"])
            card["opening"] = "" if row["live"] else _label(fen, moves)
            card["cells"] = row["draft"] or _cells(fen, moves)
            if row["draft"]:
                card["draft"] = True
            results.append(card)
            if len(results) == limit:
                break
    return results
