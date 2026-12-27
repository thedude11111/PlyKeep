"""Read the physical reports for one completed game, independently of its score.

A read can contain several frames. Show them in wire order, then the decisions
recorded against that read. A move may be accepted *after* a reply is visible.
Never turn a saved move, manual correction or PGN position into sensor data.
"""

import json
from pathlib import Path

import chess

from .backup import _reader
from .protocol import Decoder, dump_to_cells, update_cells
from .reconcile import orient
from .recorder import START
from .timeline import _boundary_column

# Bound work even on a recorder with months of idle USB traffic. The complete
# transcript remains available with the timeline command.
_MAX_EVENTS = 60_000
_MAX_CHUNKS = 150_000
_MAX_BYTES = 8 * 1024 * 1024
_MAX_STEPS = 8192
_PRELUDE_CHUNKS = 512
_PRELUDE_EVENTS = 2048
_LIMIT = "This recording is too long for visual replay. Use the timeline export."
_MISSING = "No complete sensor history for this game. Check the original recorder archive."
_LEGACY = "This recording lacks exact event ordering. Use the timeline export."
_SHARED = "One USB read overlaps two games. Review it with the timeline export."


def _window(db, game_id):
    """The opening read can precede game allocation, even for a whole draft."""
    if _boundary_column(db) != "rx_boundary":
        raise ValueError(_LEGACY)
    game = db.execute(
        "SELECT live, json_extract(data, '$.source'), json_type(data, '$.rotated') "
        "FROM games WHERE id=?",
        (game_id,),
    ).fetchone()
    if not game:
        raise LookupError("Game not found")
    if game[0] or game[1] != "board" or game[2] not in ("true", "false"):
        raise ValueError("Choose a finished game from the USB recorder.")
    start = db.execute(
        "SELECT id, rx_boundary, kind, run, at FROM events "
        "WHERE game_id=? AND kind IN ('started','resumed','draft_saved') ORDER BY id LIMIT 1",
        (game_id,),
    ).fetchone()
    end = db.execute(
        "SELECT id, rx_boundary, json_extract(detail,'$.reason') FROM events "
        "WHERE game_id=? AND kind='finished' ORDER BY id DESC LIMIT 1",
        (game_id,),
    ).fetchone()
    if not start or not end or end[0] <= start[0]:
        raise ValueError(_MISSING)
    if start[2] != "resumed":
        # Never reach back through a previous game to find a ready marker.
        start = db.execute(
            "SELECT id, rx_boundary, kind, run, at FROM events WHERE id BETWEEN ? AND ? "
            "AND kind IN ('ready','started','resumed','draft_saved','finished') "
            "ORDER BY id DESC LIMIT 1",
            (start[0] - _MAX_EVENTS, start[0] - 1),
        ).fetchone()
        if not start or start[2] != "ready":
            raise ValueError(_MISSING)
    if start[1] is None or end[1] is None:
        raise ValueError(_LEGACY)
    if not 0 < start[1] <= end[1]:
        raise ValueError(_MISSING)
    if end[0] - start[0] >= _MAX_EVENTS or end[1] - start[1] >= _MAX_CHUNKS:
        raise ValueError(_LIMIT)
    # A manual finish or reset runs between reads. An automatic ending
    # could occur inside a read also containing a new game. There is no
    # frame offset within that read at which to split the two histories.
    if (
        end[2] not in ("manual", "pieces reset")
        and db.execute(
            "SELECT 1 FROM events WHERE id BETWEEN ? AND ? AND kind IN ('ready','resumed') "
            "AND rx_boundary=?",
            (end[0] + 1, end[0] + _MAX_EVENTS, end[1]),
        ).fetchone()
    ):
        raise ValueError(_SHARED)
    size, largest = db.execute(
        "SELECT SUM(length(raw)), MAX(length(raw)) FROM chunks WHERE id BETWEEN ? AND ?",
        (max(1, start[1] - _PRELUDE_CHUNKS + 1), end[1]),
    ).fetchone()
    if not size:
        raise ValueError(_MISSING)
    if size > _MAX_BYTES or largest > 65536:
        raise ValueError(_LIMIT)
    return start, end, game[2] == "true"


def _piece(symbol):
    piece = chess.Piece.from_symbol(symbol)
    return ("White " if piece.color else "Black ") + chess.piece_name(piece.piece_type)


def _square(i):
    return chess.square_name(chess.square_mirror(i))


class _Trace:
    def __init__(self, rotated, run):
        self.rotated = rotated
        self.run = run
        self.decoder = Decoder()
        self.steps = []
        self.raw = None
        self.readings = self.gaps = 0
        self.connected = True
        self.accept_after = 0.0
        self.awaiting = False
        self.invalid_read = None

    def add(self, at, kind, text, squares=(), ply=None):
        if len(self.steps) >= _MAX_STEPS:
            raise ValueError(_LIMIT)
        self.steps.append(
            {
                "at": at,
                "kind": kind,
                "text": text,
                "cells": orient(self.raw, self.rotated) if self.raw else None,
                "squares": list(squares),
                "ply": ply,
            }
        )

    def lose(self, at, text, kind="gap"):
        if self.raw or not self.steps:
            self.gaps += 1
            self.raw = None
            self.add(at, kind, text)
        elif kind == "invalid":
            self.add(at, kind, text)

    def check_run(self, run, at):
        if run == self.run:
            return
        # An unallocated draft can be saved on restart before any USB
        # connection or gap event. Its last read belongs to the old run.
        self.run = run
        self.decoder.finish()
        self.connected = self.awaiting = False
        self.invalid_read = None
        self.lose(at, "Recorder restarted mid-game.")

    def observe(self, frame):
        before = self.raw
        if frame.kind == "dump":
            self.raw = dump_to_cells(frame.payload)
        elif frame.kind == "field" and before is not None:
            self.raw = update_cells(before, frame.payload)
        elif frame.kind == "invalid":
            raise ValueError(frame.error)
        return before

    def begin(self, db, start):
        """Decode a bounded prelude without showing setup or the previous game."""
        event_id, marker, kind, run, anchor_at = start
        previous = db.execute(
            "SELECT json_extract(detail,'$.reason') FROM events WHERE id BETWEEN ? AND ? "
            "AND kind='finished' AND rx_boundary=? ORDER BY id DESC LIMIT 1",
            (event_id - _PRELUDE_EVENTS, event_id - 1, marker),
        ).fetchone()
        if previous and kind == "ready" and previous[0] not in ("manual", "pieces reset"):
            raise ValueError(_SHARED)
        # A dump can span 67 one-byte reads. Seed the decoder and, for a
        # field completing setup, its baseline from the same connection.
        first = max(1, marker - _PRELUDE_CHUNKS + 1)
        connection = db.execute(
            "SELECT id, rx_boundary, elapsed FROM events WHERE id BETWEEN ? AND ? "
            "AND run=? AND kind='connection' ORDER BY id DESC LIMIT 1",
            (event_id - _PRELUDE_EVENTS, event_id - 1, run),
        ).fetchone()
        if connection:
            ident, boundary, elapsed = connection
            if boundary is None:
                raise ValueError(_LEGACY)
            first = max(first, boundary + 1)
            self.accept_after = elapsed + 0.5
            # Quarantined bytes must never complete a split startup frame.
            awaiting = False
            for rx, cmd in db.execute(
                "SELECT rx_boundary, json_extract(detail,'$.hex') FROM events "
                "WHERE id BETWEEN ? AND ? AND run=? AND kind='sent' ORDER BY id",
                (ident - 1, event_id, run),
            ):
                if cmd in ("4d", "44"):
                    awaiting = True
                elif cmd == "42" and awaiting:
                    if rx is None:
                        raise ValueError(_LEGACY)
                    first = max(first, rx + 1)
                    break
        rows = db.execute(
            "SELECT id, at, elapsed, raw FROM chunks WHERE id BETWEEN ? AND ? AND run=? ORDER BY id",
            (first, marker, run),
        )
        seen_at = idx = None
        for idx, at, elapsed, data in rows:
            if elapsed < self.accept_after:
                continue
            frames = self.decoder.feed(data)
            for n, frame in enumerate(frames):
                try:
                    self.observe(frame)
                except ValueError:
                    self.raw = None
                    continue
                if frame.kind not in ("dump", "field") or not self.raw:
                    continue
                if frame.kind == "dump" or kind == "ready":
                    seen_at = at
                if (
                    idx == marker
                    and kind == "ready"
                    and not previous
                    and orient(self.raw, self.rotated) == START
                ):
                    self.show(at)
                    # Opening fields may be in the same read as the start.
                    self.frames(idx, at, frames[n + 1 :])
                    return
        if idx != marker:
            raise ValueError(_MISSING)
        # Use only the final layout of a read that ended the previous
        # game or preceded a manual resume. It may contain unrelated play.
        if seen_at and self.raw and (kind == "resumed" or orient(self.raw, self.rotated) == START):
            self.show(seen_at)
        else:
            self.lose(anchor_at, "Opening layout unavailable. Waiting for a full reading.")

    def show(self, at, before=None, field=False):
        self.readings += 1
        if before is None:
            self.add(at, "dump", "Board position received")
            return
        old, new = orient(before, self.rotated), orient(self.raw, self.rotated)
        changes = [i for i in range(64) if old[i] != new[i]]
        squares = [_square(i) for i in changes]
        if not field:
            count = len(changes)
            self.add(
                at,
                "dump",
                f"Full reading · {count} square{'s' if count != 1 else ''} changed",
                squares,
            )
            return
        i, square = changes[0], squares[0]
        if new[i] == ".":
            self.add(at, "lift", f"{_piece(old[i])} lifted from {square}", squares)
        elif old[i] == ".":
            self.add(at, "place", f"{_piece(new[i])} placed on {square}", squares)
        else:
            self.add(at, "replace", f"{square} · {_piece(old[i])} → {_piece(new[i])}", squares)

    def frames(self, idx, at, frames):
        for frame in frames:
            try:
                before = self.observe(frame)
            except ValueError:
                self.invalid_read = idx
                self.lose(at, "Damaged USB report. Waiting for a full reading.", "invalid")
            else:
                if before != self.raw:
                    self.show(at, before, frame.kind == "field")

    def event(self, marker, at, elapsed, kind, info):
        if kind == "sent":
            if info.get("hex") in ("4d", "44") and not self.raw:
                self.awaiting = True
            elif info.get("hex") == "42" and self.awaiting:
                self.awaiting = False
                self.decoder.finish()
        elif kind == "connection":
            self.lose(at, "USB connection interrupted")
            self.decoder.finish()
            self.connected = info.get("code") == "connected"
            self.accept_after = elapsed + 0.5
            if self.connected:
                self.add(at, kind, "USB connected. Waiting for a fresh reading.")
        elif kind in ("invalid", "gap"):
            # A bad frame and a fresh dump can share a single read. The
            # recorder logs a different gap reason before game allocation.
            if marker == self.invalid_read and (
                kind == "invalid"
                or info.get("reason", "").startswith(("Malformed input", "Opening interrupted"))
            ):
                return
            self.decoder.finish()
            if kind == "invalid":
                self.lose(at, "Incomplete USB report", kind)
            else:
                restart = info.get("reason", "").startswith("Recorder restarted")
                self.lose(
                    at,
                    "Recorder restarted mid-game."
                    if restart
                    else "Recording interrupted. Position unknown.",
                )
        elif kind == "move":
            manual = info.get("cause") == "manual correction"
            verb = "Entered" if manual else "Recorded"
            self.add(at, kind, f"{verb} {info['san'][:16]}", ply=info["ply"])
        elif kind == "correction":
            self.add(
                at, kind, f"Correction · {info['rollback']} undone, {len(info['added'])} added"
            )
        elif kind == "adjustment":
            self.add(at, kind, f"Adjusted {info['previous'][:5]} → {info['replacement'][:5]}")
        elif kind == "attention":
            squares = info.get("issue", {}).get("squares", [])
            self.add(
                at,
                kind,
                "Position needed checking",
                [s for s in squares if s in chess.SQUARE_NAMES][:64],
            )
        elif kind == "pending_at_reset":
            self.add(at, kind, "Unsettled move before reset")
        elif kind in ("draft", "draft_saved"):
            self.add(at, "draft", "Unconfirmed position kept for review")
        elif kind == "resumed":
            self.add(at, kind, f"Resumed after {len(info['provided'])} manually entered half-moves")
        elif kind == "finished":
            self.add(at, kind, "Recording finished")


def sensor_trace(path: Path, game_id: int) -> dict:
    """Return changes and decisions in append order, with White at the bottom.

    Repeated equal positions, clocks and routine requests do not create steps.
    A null layout means the last reading is no longer reliable.
    """
    if type(game_id) is not int or not 0 < game_id < 2**63:
        raise ValueError("Choose a game from the recorder.")
    with _reader(Path(path)) as db:
        start, end, rotated = _window(db, game_id)
        trace = _Trace(rotated, start[3])
        trace.begin(db, start)
        chunks = db.execute(
            "SELECT id, at, elapsed, raw, game_id, run FROM chunks "
            "WHERE id BETWEEN ? AND ? ORDER BY id",
            (start[1] + 1, end[1]),
        )
        events = db.execute(
            "SELECT rx_boundary, at, elapsed, kind, "
            "CASE WHEN length(CAST(detail AS BLOB)) <= 65536 THEN detail END, game_id, run "
            "FROM events "
            "WHERE id BETWEEN ? AND ? AND kind IN "
            "('ready','started','sent','connection','invalid','gap','move','correction','adjustment',"
            "'attention','pending_at_reset','draft','draft_saved','resumed','finished') "
            "ORDER BY id",
            (start[0], end[0]),
        )
        # Merge by the single-writer chunk boundary, not UTC or event elapsed
        # time. Both clocks can jump and a settled move can be backdated.
        last = start[1]
        for marker, at, elapsed, kind, detail, owner, run in events:
            if detail is None:
                raise ValueError(_LIMIT)
            if marker is None:
                raise ValueError(_LEGACY)
            if not last <= marker <= end[1] or owner not in (None, game_id):
                raise ValueError(_MISSING)
            while last < marker:
                item = next(chunks, None)
                if not item or item[0] != last + 1 or item[4] not in (None, game_id):
                    raise ValueError(_MISSING)
                last, stamp, seconds, data, _, chunk_run = item
                trace.check_run(chunk_run, stamp)
                if trace.connected and not trace.awaiting and seconds >= trace.accept_after:
                    trace.frames(last, stamp, trace.decoder.feed(data))
            trace.check_run(run, at)
            try:
                trace.event(marker, at, elapsed, kind, json.loads(detail))
            except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
                raise ValueError(_MISSING) from exc
        if not trace.readings:
            raise ValueError(_MISSING)
        return {
            "steps": trace.steps,
            "rotated": rotated,
            "readings": trace.readings,
            "gaps": trace.gaps,
        }
