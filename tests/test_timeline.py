"""Private, disposable ledger fixtures. No real devices or production data."""

import json
import sqlite3
from contextlib import closing

import pytest

from dgtledger.protocol import Decoder, dump_to_cells, update_cells
from dgtledger.recorder import START, Recorder
from dgtledger.store import APP_ID, Store
from dgtledger.timeline import iter_timeline, run_info


@pytest.fixture
def ledger(tmp_path):
    with closing(Store(tmp_path / "board #1.sqlite3")) as store:
        yield store


def _dump(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(ch) for ch in cells)


@pytest.mark.parametrize("legacy", [True, False])
def test_reconnects_startup_and_independent_replay(ledger, legacy):
    rec = Recorder(ledger)
    chunks = []
    startup = bytes.fromhex("93 00 05 04 02")
    e4 = bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01")
    e5 = bytes.fromhex("8e 00 05 0c 00 8e 00 05 1c 07")

    position = START
    for i in range(3):
        t = 5 * i
        with ledger.transaction():
            ledger.event("sent", rec.game_id, now=t, hex="44")
        rec.status("connected", "fixture", now=t + 0.01)
        dump = _dump(position)
        moves = [e4, e5, b""][i]
        for n, data in enumerate([startup, dump[:3], dump[3:], moves[:2], moves[2:], e5[:2]]):
            if not data:
                continue
            chunks.append(data)
            rec.feed(data, now=t + n * 0.7 + 0.04)
            if n == 4:
                rec.tick(now=t + 3.4)
        position = rec.physical
        rec.status("disconnected", "fixture", now=t + 4.0)

    if legacy:
        with ledger.transaction():
            ledger.db.execute("UPDATE events SET rx_boundary=NULL")
    game = ledger.active()
    assert game["moves"] == ["e2e4", "e7e5"]
    rows = list(iter_timeline(ledger.path))
    assert rows == json.loads(json.dumps(rows))
    assert [bytes.fromhex(r["hex"]) for r in rows if r["type"] == "rx"] == chunks
    assert [r["hex"] for r in rows if r["type"] == "tx"] == ["44"] * 3
    assert any(r["game_id"] is None and r["type"] == "rx" for r in rows)
    assert any(r["game_id"] == game["id"] and r["type"] == "rx" for r in rows)
    assert [r["detail"]["uci"] for r in rows if r["kind"] == "move"] == game["moves"]
    assert sum(r["kind"] == "invalid" for r in rows) == 3

    # Replay packets without Recorder. Discard the split tail on each disconnect.
    decoder = Decoder()
    result = []
    cells = None
    for row in rows:
        if row["kind"] == "connection" and row["detail"]["code"] == "disconnected":
            assert [f.raw for f in decoder.finish()] == [e5[:2]]
            result.append(cells)
        if row["type"] == "rx":
            for frame in decoder.feed(bytes.fromhex(row["hex"])):
                if frame.kind == "dump":
                    cells = dump_to_cells(frame.payload)
                if frame.kind == "field":
                    cells = update_cells(cells, frame.payload)
    assert len(result) == 3 and result[0] != result[1] == result[2] == position
    (info,) = run_info(ledger.path)
    counts = ledger.counts()
    assert info["run"] == ledger.run and info["sent"] == 3
    assert info["bytes"] == sum(map(len, chunks))
    assert info["chunks"] == counts["chunks"]
    assert info["events"] == counts["events"]
    assert info["label"] and info["first_at"] and info["last_at"]


@pytest.mark.parametrize("filtered", [True, False])
def test_wal_export_pins_snapshot_while_writer_commits(ledger, filtered):
    with ledger.transaction():
        ledger.event("before", now=1)
        ledger.chunk(b"\x01", None, 2)
        ledger.event("review", now=3, note="Café — test")
    with closing(iter_timeline(ledger.path, ledger.run if filtered else None)) as records:
        assert next(records)["kind"] == "before"
        with ledger.transaction():
            ledger.chunk(b"\x02", None, 4)
            ledger.event("after", now=5)
            assert [r["kind"] for r in iter_timeline(ledger.path)] == ["before", "chunk", "review"]
            assert run_info(ledger.path)[0]["chunks"] == 1
        remaining = list(records)
    assert [r["kind"] for r in remaining] == ["chunk", "review"]
    assert remaining[-1]["detail"] == {"note": "Café — test"}
    assert [r["kind"] for r in iter_timeline(ledger.path)] == [
        "before",
        "chunk",
        "review",
        "chunk",
        "after",
    ]
    assert run_info(ledger.path)[0]["chunks"] == 2


def test_clock_reset_backdating_and_sparse_runs(ledger, monkeypatch):
    # Reverse UTC while a monotonic process is running. Then reboot.
    times = iter(f"2026-12-26T02:30:{sec:02d}.000+00:00" for sec in range(20, 0, -1))
    monkeypatch.setattr("dgtledger.store.utc", lambda: next(times))
    with ledger.transaction():
        ledger.run = "raw-start"
        ledger.chunk(b"a", None, 500)
        ledger.run = "first"
        ledger.event("opening", now=800)
        ledger.chunk(b"b", None, 805)
        ledger.event("ready", now=805)
        ledger.event("move", now=803)  # Delayed confirmation refers to an earlier observation.
        ledger.chunk(b"c", None, 810)
        ledger.run = "raw-only"
        ledger.chunk(b"d", None, 0.1)
        ledger.run = "next"
        ledger.event("opening", now=0)
        ledger.chunk(b"e", None, 1)
        ledger.run = "notes"
        ledger.event("annotation", now=2)

    rows = list(iter_timeline(ledger.path))
    summaries = run_info(ledger.path)
    assert [s["run"] for s in summaries] == ["raw-start", "first", "raw-only", "next", "notes"]
    assert summaries[1]["first_at"] > summaries[1]["last_at"]
    assert rows == [row for s in summaries for row in iter_timeline(ledger.path, s["run"])]
    first = [r for r in rows if r["run"] == "first"]
    assert [r["kind"] for r in first] == ["opening", "chunk", "ready", "move", "chunk"]
    assert [r["elapsed"] for r in first] == [800, 805, 805, 803, 810]
    assert [r["id"] for r in rows if r["type"] == "rx"] == [1, 2, 3, 4, 5]
    assert [r["id"] for r in rows if r["type"] == "event"] == [1, 2, 3, 4, 5]
    assert not list(iter_timeline(ledger.path, "first' OR 1=1 --"))


def test_empty_and_missing_files(ledger, tmp_path):
    assert not run_info(ledger.path)
    assert not list(iter_timeline(ledger.path))
    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        list(iter_timeline(path))
    assert not path.exists()


@pytest.mark.parametrize("app, version", [(0, 1), (0x4447544C, 2)])
def test_unrelated_or_incompatible_file(tmp_path, app, version):
    path = tmp_path / "foreign.db"
    with closing(sqlite3.connect(path)) as db:
        for table in ("games", "events", "chunks"):
            db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        db.execute(f"PRAGMA application_id={app}")
        db.execute(f"PRAGMA user_version={version}")
    original = path.read_bytes()
    with pytest.raises(ValueError):
        run_info(path)
    with pytest.raises(ValueError):
        list(iter_timeline(path))
    assert path.read_bytes() == original


def test_tied_timestamps_preserve_setup_input_then_derived_events(ledger):
    with ledger.transaction():
        ledger.event("connection", now=1, code="opening")
        ledger.event("sent", now=1, hex="44")
        ledger.event("connection", now=1, code="connected")
        ledger.chunk(_dump(START), None, 1)
        ledger.event("ready", now=1)
        ledger.event("connection", now=1, code="disconnected")
    assert [r["kind"] for r in iter_timeline(ledger.path)] == [
        "connection",
        "sent",
        "connection",
        "chunk",
        "ready",
        "connection",
    ]


def test_one_statement_boundaries_override_reversed_clocks(ledger, monkeypatch):
    times = iter(f"2026-12-26T02:30:{sec:02d}.000+00:00" for sec in range(30, 0, -1))
    monkeypatch.setattr("dgtledger.store.utc", lambda: next(times))
    with ledger.transaction():
        ledger.event("before", now=30)
        ledger.chunk(b"\x11", None, 20)
        ledger.event("sent", now=10, hex="42")
        ledger.chunk(b"\x22", None, 0)
        ledger.event("sent", now=0, hex="4d")
        ledger.event("move", now=-10)
        ledger.chunk(b"\x33", None, -20)
    rows = list(iter_timeline(ledger.path))
    assert [row["kind"] for row in rows] == [
        "before",
        "chunk",
        "sent",
        "chunk",
        "sent",
        "move",
        "chunk",
    ]
    assert [r["rx_boundary"] for r in rows if r["type"] != "rx"] == [0, 1, 2, 2]
    (summary,) = run_info(ledger.path)
    assert summary["first_at"] == rows[0]["at"]
    assert summary["last_at"] == rows[-1]["at"]


def test_pre_marker_snapshot_remains_readable_and_migration_is_idempotent(tmp_path):
    path = tmp_path / "original.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            PRAGMA application_id={APP_ID};
            PRAGMA user_version=1;
            CREATE TABLE games(id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE,
              live INTEGER NOT NULL DEFAULT 0, origin TEXT UNIQUE, data TEXT NOT NULL, analysis TEXT);
            CREATE TABLE events(id INTEGER PRIMARY KEY, run TEXT NOT NULL, game_id INTEGER,
              at TEXT NOT NULL, elapsed REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, run TEXT NOT NULL, game_id INTEGER,
              at TEXT NOT NULL, elapsed REAL NOT NULL, raw BLOB NOT NULL);
            INSERT INTO events VALUES(1, 'old', NULL, '2026-01-01T00:00:01Z', 1, 'sent',
              '{{"hex":"44"}}');
            INSERT INTO chunks VALUES(8, 'old', NULL, '2026-01-01T00:00:02Z', 2, X'9300050402');
            INSERT INTO events VALUES(2, 'old', NULL, '2026-01-01T00:00:02Z', 2, 'ready', '{{}}');
        """)
    before = path.read_bytes()
    historical = list(iter_timeline(path))
    assert [row["type"] for row in historical] == ["tx", "rx", "event"]
    assert historical[0]["rx_boundary"] is historical[-1]["rx_boundary"] is None
    assert run_info(path)[0]["bytes"] == 5
    assert path.read_bytes() == before

    with closing(Store(path)) as db, db.transaction():
        db.event("next", now=0)
        db.chunk(b"b", None, -0.5)
        db.event("last", now=-1)
    with closing(Store(path)) as db:
        columns = [
            r for r in db.db.execute("PRAGMA table_info(events)") if r["name"] == "rx_boundary"
        ]
        assert len(columns) == 1
        assert columns[0]["type"] == "INTEGER" and columns[0]["notnull"] == 0
        assert db.db.execute("PRAGMA user_version").fetchone()[0] == 1
    after = list(iter_timeline(path))
    assert after[:3] == historical
    assert [r["kind"] for r in after[3:]] == ["next", "chunk", "last"]
    assert [after[3]["rx_boundary"], after[-1]["rx_boundary"]] == [8, 9]


def test_unmarked_prefix_cannot_shift_new_event_past_a_later_read(ledger):
    with ledger.transaction():
        ledger.event("legacy", now=100)
        ledger.db.execute("UPDATE events SET rx_boundary=NULL")
        ledger.event("exact", now=50)
        ledger.chunk(b"raw", None, 1)
    rows = list(iter_timeline(ledger.path))
    assert [r["kind"] for r in rows] == ["legacy", "exact", "chunk"]


def test_first_appearances_and_interleaved_runs(ledger):
    with ledger.transaction():
        ledger.run = "event-only"
        ledger.event("open", now=100)
        ledger.run = "late-event"
        ledger.chunk(b"first", None, 10)
        ledger.run = "middle"
        ledger.event("opening", now=5)
        ledger.run = "late-event"
        ledger.event("done", now=2)
        ledger.run = "middle"
        ledger.chunk(b"last", None, 1)
        ledger.run = "rx-only"
        ledger.chunk(b"only", None, 0)
    rows = list(iter_timeline(ledger.path))
    assert [s["run"] for s in run_info(ledger.path)] == [
        "event-only",
        "late-event",
        "middle",
        "rx-only",
    ]
    assert [r["kind"] for r in rows] == ["open", "chunk", "done", "opening", "chunk", "chunk"]
    assert rows == [r for s in run_info(ledger.path) for r in iter_timeline(ledger.path, s["run"])]


def test_rollback_does_not_leak_a_boundary(ledger):
    with ledger.transaction():
        ledger.chunk(b"saved", None, 1)
    with pytest.raises(RuntimeError), ledger.transaction():
        ledger.chunk(b"interrupted", None, 2)
        ledger.event("uncommitted", now=2)
        raise RuntimeError
    with ledger.transaction():
        ledger.event("after", now=0)
    rows = list(iter_timeline(ledger.path))
    assert [r["kind"] for r in rows] == ["chunk", "after"]
    assert rows[-1]["rx_boundary"] == 1
