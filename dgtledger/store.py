"""Single-writer SQLite journal. Callers hold lock across a complete capture decision."""

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import chess

SCHEMA = """
CREATE TABLE IF NOT EXISTS games(
 id INTEGER PRIMARY KEY,
 uid TEXT NOT NULL UNIQUE,
 live INTEGER NOT NULL DEFAULT 0,
 origin TEXT UNIQUE,
 data TEXT NOT NULL,
 analysis TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS only_one_live ON games(live) WHERE live = 1;
CREATE TABLE IF NOT EXISTS chunks(
 id INTEGER PRIMARY KEY, run TEXT NOT NULL, game_id INTEGER,
 at TEXT NOT NULL, elapsed REAL NOT NULL, raw BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, run TEXT NOT NULL, game_id INTEGER,
 at TEXT NOT NULL, elapsed REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL,
 rx_boundary INTEGER
);
CREATE INDEX IF NOT EXISTS event_game ON events(game_id,id);
CREATE INDEX IF NOT EXISTS chunk_game ON chunks(game_id,id);
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
PRAGMA user_version=1;
"""
APP_ID = 0x4447544C
DEFAULTS = {
    "white": "White",
    "black": "Black",
    "event": "Over the board",
    "site": "Local",
    "round": "?",
}


def has_rx_boundary(db: sqlite3.Connection) -> bool:
    """Early v1 journals have no cross-table insertion marker."""
    return any(c[1] == "rx_boundary" for c in db.execute("PRAGMA table_info(events)"))


def utc():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_game(source="board", **overrides):
    started = overrides.pop("started", None) or utc()
    if "date" not in overrides:
        # An opening can settle, resume or be confirmed on a later day.
        # Derive the played date once in the recorder's local time zone.
        overrides["date"] = datetime.fromisoformat(started).astimezone().strftime("%Y.%m.%d")
    return dict(
        {
            **DEFAULTS,
            "result": "*",
            "start_fen": chess.STARTING_FEN,
            "moves": [],
            "notes": "",
            "source": source,
            "started": started,
            "ended": None,
            "times": [],
            "flags": [],
            "rotated": False,
            "uid": str(uuid.uuid4()),
            "revision": 0,
        },
        **overrides,
    )


def unpack(row):
    if row is None:
        raise LookupError("Game not found")
    return dict(
        json.loads(row["data"]),
        id=row["id"],
        uid=row["uid"],
        live=bool(row["live"]),
        analysed=row["analysis"] is not None,
    )


class Store:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        if self.path.exists() and self.path.stat().st_nlink > 1:
            raise ValueError("Use a single local path for the ledger, without hard links.")
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self.lock = threading.RLock()
        self.run = str(uuid.uuid4())
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
        self.db.row_factory = sqlite3.Row
        try:
            app = self.db.execute("PRAGMA application_id").fetchone()[0]
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if app != APP_ID and (app or self.db.execute("SELECT 1 FROM sqlite_master").fetchone()):
                raise ValueError("This file is not a PlyKeep database. Choose a different path.")
            if version not in (0, 1):
                raise ValueError("Unsupported PlyKeep file version")
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA busy_timeout=5000")
            with self.db:
                self.db.executescript(f"BEGIN IMMEDIATE; PRAGMA application_id={APP_ID};\n{SCHEMA}")
                # Leave existing v1 rows NULL. No clock can recover an exact historical order.
                if not has_rx_boundary(self.db):
                    self.db.execute("ALTER TABLE events ADD COLUMN rx_boundary INTEGER")
        except BaseException:
            self.db.close()
            raise

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def close(self):
        with self.lock:
            self.db.close()

    def get(self, game_id):
        with self.lock:
            return unpack(self.db.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone())

    def active(self):
        with self.lock:
            row = self.db.execute("SELECT * FROM games WHERE live=1").fetchone()
            return unpack(row) if row else None

    def listing(self, limit=500, before=None):
        with self.lock:
            rows = self.db.execute(
                """
            SELECT id,uid,live,analysis IS NOT NULL AS analysed,
              json_extract(data,'$.white') AS white, json_extract(data,'$.black') AS black,
              json_extract(data,'$.event') AS event, json_extract(data,'$.date') AS date,
              json_extract(data,'$.result') AS result, json_extract(data,'$.source') AS source,
              json_extract(data,'$.termination') AS termination,
              json_extract(data,'$.flags') AS flags,json_array_length(data,'$.moves') AS plies,
              json_extract(data,'$.revision') AS revision
              FROM games WHERE id < ? ORDER BY id DESC LIMIT ?
            """,
                (before if before is not None else 2**63 - 1, limit),
            )
            return [dict(r, flags=json.loads(r["flags"])) for r in rows]

    def insert(self, game, *, live=False, origin=None):
        result = self.db.execute(
            "INSERT INTO games(uid,live,origin,data) VALUES(?,?,?,?)",
            (game["uid"], live, origin, json.dumps(game)),
        )
        self._changed()
        return self.get(result.lastrowid)

    def _changed(self):
        # Per-library cursor for other tabs and the separate desktop pull process.
        self.db.execute("""
          INSERT INTO settings VALUES('library_revision','1')
          ON CONFLICT(name) DO UPDATE SET value=CAST(value AS INTEGER)+1
        """)

    def find_origin(self, origin):
        row = self.db.execute("SELECT * FROM games WHERE origin=?", (origin,)).fetchone()
        return unpack(row) if row else None

    def save(self, game, *, invalidate=False):
        body = {k: v for k, v in game.items() if k not in {"id", "live", "analysed"}}
        body["revision"] += 1
        cursor = self.db.execute(
            """
         UPDATE games SET data=?, live=?, analysis=CASE WHEN ? THEN NULL ELSE analysis END
         WHERE id=? AND json_extract(data,'$.revision')=?
        """,
            (json.dumps(body), game["live"], invalidate, game["id"], game["revision"]),
        )
        if cursor.rowcount != 1:
            raise ValueError("The game changed. Reload it before saving.")
        self._changed()
        game["revision"] += 1
        if invalidate:
            game["analysed"] = False

    def put_analysis(self, game_id, result):
        self.db.execute(
            "UPDATE games SET analysis=? WHERE id=? AND live=0",
            (json.dumps(result, allow_nan=False), game_id),
        )
        self._changed()

    def analysis(self, game_id):
        with self.lock:
            row = self.db.execute("SELECT analysis FROM games WHERE id=?", (game_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def event(self, kind, game_id=None, *, now=None, **detail):
        self.db.execute(
            # Single SQLite statement, including any chunks added in this transaction.
            "INSERT INTO events(run,game_id,at,elapsed,kind,detail,rx_boundary) "
            "VALUES(?,?,?,?,?,?,(SELECT COALESCE(MAX(id),0) FROM chunks))",
            (
                self.run,
                game_id,
                utc(),
                now if now is not None else time.monotonic(),
                kind,
                json.dumps(detail),
            ),
        )

    def chunk(self, data, game_id, now):
        self.db.execute(
            "INSERT INTO chunks(run,game_id,at,elapsed,raw) VALUES(?,?,?,?,?)",
            (self.run, game_id, utc(), now, data),
        )

    def events(self, game_id=None, limit=60):
        with self.lock:
            query = "SELECT * FROM events " + ("WHERE game_id=? " if game_id else "")
            rows = self.db.execute(
                query + "ORDER BY id DESC LIMIT ?", (game_id, limit) if game_id else (limit,)
            )
            return [dict(r, detail=json.loads(r["detail"])) for r in rows]

    def setting(self, name, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
            return json.loads(row[0]) if row else default

    def set_setting(self, name, value):
        self.db.execute(
            "INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
            (name, json.dumps(value)),
        )

    def counts(self):
        with self.lock:
            return {
                name: self.db.execute(f"SELECT IFNULL(MAX(id),0) FROM {name}").fetchone()[0]
                for name in ("games", "events", "chunks")
            }
