"""Read an offline or live PlyKeep transcript without claiming the USB port.

Each event records the latest chunk ID at insertion. This gives exact
within-run append order even for delayed confirmations, identical timestamps
and clock jumps. Preserve both clocks as recorded. Runs are grouped by first
appearance, so simultaneous writers in different runs can overlap in time.

Older v1 events have rx_boundary=None. Their cross-table order is approximate.
Merge by monotonic time within that run, preferring startup and TX before RX
on ties. Keep table ID order and respect connection boundaries.

The read-only SQLite transaction pins one committed snapshot until the
iterator is closed. Consume it in one thread and close it on early exit.
Exports include raw device traffic and personal game details. Keep them private.
"""

import json
import sqlite3
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .backup import _reader
from .store import APP_ID, has_rx_boundary


@dataclass(slots=True)
class _Run:
    run: str
    chunks: int = 0
    events: int = 0
    sent: int = 0
    bytes: int = 0
    rx_first: int = 0
    rx_last: int = 0
    event_first: int = 0
    event_last: int = 0
    first_boundary: int | None = None
    last_boundary: int | None = None
    first: tuple[float, str] = (float("inf"), "")
    event_tail: tuple[float, str] = (float("-inf"), "")
    rx_tail: tuple[float, str] = (float("-inf"), "")

    @property
    def last_at(self) -> str:
        if self.last_boundary is None:
            return max(self.event_tail, self.rx_tail)[1]
        return (self.rx_tail if self.rx_last > self.last_boundary else self.event_tail)[1]


def _boundary_column(db: sqlite3.Connection) -> str:
    """Read older snapshots directly without running the Store migration."""
    if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        raise ValueError("Expected a PlyKeep database")
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise ValueError("Unsupported PlyKeep file version")
    return "rx_boundary" if has_rx_boundary(db) else "NULL"


def _runs(db: sqlite3.Connection, column: str) -> Iterator[_Run]:
    # No index on run in schema 1. Keep one summary per run, never all the
    # packets. Bounds avoid scanning the entire ledger again for each run.
    runs = {}
    for idx, run, at, elapsed, sent, marker in db.execute(
        f"SELECT id,run,at,elapsed,kind='sent',{column} FROM events ORDER BY id"
    ):
        if run not in runs:
            runs[run] = _Run(run, event_first=idx)
        info = runs[run]
        if not info.events:
            info.first = (elapsed, at)
            info.first_boundary = marker
        info.last_boundary = marker
        info.event_tail = (elapsed, at)
        info.event_last = idx
        info.events += 1
        info.sent += sent

    by_first_chunk = deque()
    for idx, run, at, elapsed, size in db.execute(
        "SELECT id,run,at,elapsed,length(raw) FROM chunks ORDER BY id"
    ):
        if run not in runs:
            runs[run] = _Run(run)
        info = runs[run]
        if not info.chunks:
            by_first_chunk.append(info)
            info.rx_first = idx
            if (
                idx <= info.first_boundary
                if info.first_boundary is not None
                else elapsed < info.first[0]
            ):
                info.first = (elapsed, at)
        info.rx_tail = (elapsed, at)
        info.rx_last = idx
        info.chunks += 1
        info.bytes += size

    # Merge first appearances, including runs with only startup bytes or
    # annotations. Event order anchors historical groups without a boundary.
    emitted = set()
    for info in runs.values():
        if not info.events:
            continue
        while by_first_chunk:
            head = by_first_chunk[0]
            if head.run in emitted:
                by_first_chunk.popleft()
                continue
            if (
                head.rx_first > info.first_boundary
                if info.first_boundary is not None
                else head.events
            ):
                break
            emitted.add(head.run)
            yield by_first_chunk.popleft()
        if info.run not in emitted:
            emitted.add(info.run)
            yield info
    yield from (item for item in by_first_chunk if item.run not in emitted)


def run_info(path: Path) -> list[dict]:
    """Summarize observed runs oldest first. The event count includes sent commands."""
    with _reader(Path(path)) as db:
        column = _boundary_column(db)
        return [
            {
                "run": item.run,
                "label": f"Run {n} · {item.first[1][:19].replace('T', ' ')} UTC",
                "first_at": item.first[1],
                "last_at": item.last_at,
                "chunks": item.chunks,
                "events": item.events,
                "sent": item.sent,
                "bytes": item.bytes,
            }
            for n, item in enumerate(_runs(db, column), 1)
        ]


def _legacy_rx_first(elapsed: float, event: tuple, boundary: tuple | None) -> bool:
    if boundary and elapsed > boundary[1]:
        return False
    if elapsed != event[3]:
        return elapsed < event[3]
    if event[4] == "connection":
        return json.loads(event[5]).get("code") not in ("opening", "connected")
    return event[4] != "sent"


def _records(db: sqlite3.Connection, info: _Run, column: str) -> Iterator[dict]:
    chunks = db.execute(
        "SELECT id,game_id,at,elapsed,raw FROM chunks WHERE run=? AND id BETWEEN ? AND ? ORDER BY id",
        (info.run, info.rx_first, info.rx_last),
    )
    events = db.execute(
        f"SELECT id,game_id,at,elapsed,kind,detail,{column} FROM events "
        "WHERE run=? AND id BETWEEN ? AND ? ORDER BY id",
        (info.run, info.event_first, info.event_last),
    )
    # Only legacy rows need time-based merging. An upcoming marked event
    # also bounds any preceding unmarked events in a partially migrated run.
    boundaries = None
    boundary = None
    ceiling_id = -1
    rx, ev = next(chunks, None), next(events, None)
    while rx or ev:
        take_rx = ev is None
        if rx and ev:
            if ev[6] is not None:
                take_rx = rx[0] <= ev[6]
            else:
                if ev[0] > ceiling_id:
                    args = (info.run, ev[0], info.event_last)
                    ceiling_id, ceiling = next(
                        db.execute(
                            f"SELECT id,{column} FROM events WHERE run=? AND id BETWEEN ? AND ? "
                            f"AND {column} IS NOT NULL ORDER BY id LIMIT 1",
                            args,
                        ),
                        (info.event_last, info.rx_last),
                    )
                    boundaries = db.execute(
                        "SELECT id,elapsed FROM events WHERE run=? AND id BETWEEN ? AND ? "
                        "AND kind='connection' ORDER BY id",
                        args,
                    )
                    boundary = next(boundaries, None)
                take_rx = rx[0] <= ceiling and _legacy_rx_first(rx[3], ev, boundary)
        if take_rx:
            idx, game_id, at, elapsed, raw = rx
            row = {"type": "rx", "kind": "chunk", "hex": raw.hex()}
            rx = next(chunks, None)
        else:
            idx, game_id, at, elapsed, kind, detail, marker = ev
            row = {
                "type": "event",
                "kind": kind,
                "detail": json.loads(detail),
                "rx_boundary": marker,
            }
            if kind == "sent":
                row.update(type="tx", hex=row["detail"].get("hex"))
            if boundary and boundary[0] == idx:
                boundary = next(boundaries, None)
            ev = next(events, None)
        yield dict(row, id=idx, run=info.run, game_id=game_id, at=at, elapsed=elapsed)


def iter_timeline(path: Path, run: str | None = None) -> Iterator[dict]:
    """Stream JSON-ready RX chunks, TX commands and events, including unassigned rows.

    IDs belong to chunks for RX and events for both TX and ordinary events.
    The two clocks are at (UTC) and elapsed (recorded monotonic seconds).
    An unknown run yields no records. A single-run request skips the summary scan.
    """
    with _reader(Path(path)) as db:
        column = _boundary_column(db)
        if run is not None:
            yield from _records(db, _Run(run, rx_last=2**63 - 1, event_last=2**63 - 1), column)
        else:
            for info in _runs(db, column):
                yield from _records(db, info, column)
