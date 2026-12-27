"""Read a committed activity page independently of the USB recorder."""

import json
import sqlite3
from contextlib import closing

from .store import Store


def recent_events(store: Store, *, before=None, limit=100, game_id=None, routine=False):
    """List newest first. Pass the last returned id as the next page's before."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Choose a page size from 1 to 500.")
    for key in (before, game_id):
        if key is not None and (type(key) is not int or not 0 < key < 2**63):
            raise ValueError("Invalid event cursor or game id.")
    if type(routine) is not bool:
        raise ValueError("Choose whether to include routine position requests.")

    # Seek by rowid, or by the existing (game_id, id) index for one game.
    query = "SELECT * FROM events WHERE id <= :last"
    if game_id is not None:
        query += " AND game_id = :game"
    if not routine:
        # Filtering before LIMIT keeps the last moves visible after a long idle.
        # IS NOT also retains commands without a hex field.
        query += " AND (kind != 'sent' OR json_extract(detail, '$.hex') IS NOT '42')"
    query += " ORDER BY id DESC LIMIT :limit"
    params = {"last": (before or 2**63) - 1, "game": game_id, "limit": limit}
    with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(query, params).fetchall()
    return [dict(row, detail=json.loads(row["detail"])) for row in rows]
