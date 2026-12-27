"""The phone owns one Store and Recorder. Java owns only USB, lifecycle and presentation.

All writes are dispatched in order on a single worker. Wireless and manual copies read an
independent, committed SQLite view. UI JSON contains no device or pairing credentials.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import chess

from dgtledger import backup
from dgtledger.notation import export_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import START, Recorder, describe_game
from dgtledger.setup_board import setup_hint
from dgtledger.store import APP_ID, DEFAULTS, SCHEMA, Store, new_game, utc

VERSION, FIELDS, DUMP = 0x4D, 0x44, 0x42
STALE = 10.0


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def cursor(db):
    # App captures are immutable once closed. A later move on a live game must
    # neither trigger transfer nor acknowledge a game absent from this backup.
    row = db.execute("SELECT uid FROM games WHERE live=0 ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else ""


def _pending(db):
    return (
        db.execute("SELECT 1 FROM games WHERE live=1").fetchone()
        or db.execute(
            "SELECT 1 FROM settings WHERE name IN ('opening','draft') AND value!='null'"
        ).fetchone()
    )


def _boundary(db, previous):
    """Only an unambiguous finished recording can anchor an incremental copy."""
    game = db.execute("SELECT id FROM games WHERE uid=? AND live=0", (previous,)).fetchone()
    if not game or not db.execute("SELECT 1 FROM games WHERE id>?", game).fetchone():
        return None
    if "rx_boundary" not in {col[1] for col in db.execute("PRAGMA table_info(events)")}:
        return None
    ends = db.execute(
        "SELECT id,rx_boundary FROM events WHERE game_id=? AND kind='finished' LIMIT 2", game
    ).fetchall()
    if len(ends) != 1:
        return None
    event, chunk = ends[0]
    if (
        type(chunk) is not int
        or chunk < 1
        or not db.execute("SELECT 1 FROM chunks WHERE id=?", (chunk,)).fetchone()
    ):
        return None
    # A restored/imported game without its recording must not silently lose history.
    # Drafts can be allocated at draft_saved rather than started.
    bad = db.execute(
        """SELECT 1 FROM games g WHERE g.id>? AND (
          NOT EXISTS (SELECT 1 FROM events e WHERE e.game_id=g.id
            AND e.kind IN ('started','resumed','draft_saved') AND e.id>?)
          OR NOT EXISTS (SELECT 1 FROM events e WHERE e.game_id=g.id
            AND e.kind='finished' AND e.id>?)
          OR EXISTS (SELECT 1 FROM events e WHERE e.game_id=g.id AND e.id<=?)
        ) LIMIT 1""",
        (game[0], event, event, event),
    ).fetchone()
    return None if bad else (game[0], event, chunk)


def _incremental(db, destination, boundary):
    """Copy rows, never delete from a full backup: omitted bytes must not survive in free pages.

    Keep complete tails, including unallocated opening bytes, reconnects and shared reads.
    The overlap matches visual replay's bounded prelude; original IDs and RX markers stay
    intact. No replay/desktop modules are needed in the Android Python distribution.
    """
    game, event, chunk = boundary
    backup._check_target(destination)
    destination.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(destination)) as output:
        output.executescript(f"PRAGMA application_id={APP_ID};\n{SCHEMA}")
        for table, where, params in (
            ("games", "id>?", (game,)),
            ("events", "id>=?", (max(1, event - 2048),)),
            ("chunks", "id>=?", (max(1, chunk - 512),)),
            ("settings", "1", ()),
        ):
            rows = db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY rowid", params)
            placeholders = ",".join("?" for _ in rows.description)
            output.executemany(f"INSERT INTO {table} VALUES({placeholders})", rows)
        output.commit()
    backup.verify(destination)
    with destination.open("r+b") as file:
        os.fsync(file.fileno())


def snapshot(source, destination, automatic=False, previous=""):
    """Verify a standalone archive before Java opens it. Return its own exact cursor."""
    destination = Path(destination)
    if automatic:
        # The cursor, eligibility and every copied row share one committed read view.
        with backup._reader(Path(source)) as db:
            # A queued retry can run while the next game is still being recorded.
            # Do not allocate a full scratch copy just to discover it must wait.
            if _pending(db):
                return ""
            boundary = _boundary(db, previous) if isinstance(previous, str) and previous else None
            if boundary is not None:
                result = cursor(db)
                _incremental(db, destination, boundary)
                return result
    path = backup.private_copy(Path(source), Path(destination))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if automatic and _pending(db):
            return ""
        return cursor(db)


def _score(game):
    if game.get("live"):
        raise ValueError("Finish this game first.")
    return describe_game(game)


def _example():
    # Never inserted into the active store, transferred, or mixed into game counts.
    return _score(
        new_game(
            "sample",
            id=0,
            uid="example",
            white="White",
            black="Black",
            event="Example • Scholar’s mate",
            result="1-0",
            moves=["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"],
            termination="checkmate",
            live=False,
        )
    )


def _players(data):
    result = {}
    for name, default in DEFAULTS.items():
        value = data.get(name, default)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 255:
            raise ValueError("Use 1 to 255 characters for each name.")
        if not value.isprintable():
            raise ValueError("Use plain text on one line for each name.")
        result[name] = value.strip()
    return result


def _review_info(text, board):
    """Parse one exact principal variation, without launching a UCI subprocess.

    python-chess deliberately tolerates malformed engine messages. Validate the
    grammar first so an omitted/broken field cannot silently become a saved score.
    """
    import chess.engine

    if not isinstance(text, str) or len(text) > 16384 or "\n" in text or "\r" in text:
        raise ValueError("Expected one exact engine info line.")
    words = text.split()
    if not words or words.pop(0) != "info":
        raise ValueError("Expected one exact engine info line.")
    values = {}
    terminal = None
    pv_plies = 0
    numeric = {"depth", "seldepth", "multipv", "nodes", "nps", "hashfull", "tbhits", "time"}
    try:
        while words:
            key = words.pop(0)
            if key in values:
                raise ValueError
            if key in numeric:
                value = words.pop(0)
                if not value.isascii() or not value.isdecimal():
                    raise ValueError
                values[key] = int(value)
            elif key == "score":
                kind, number = words.pop(0), words.pop(0)
                if kind not in {"cp", "mate"} or not number.lstrip("-").isdecimal():
                    raise ValueError
                values[key] = (kind, int(number))
            elif key == "wdl":
                numbers = [words.pop(0) for _ in range(3)]
                if any(not n.isascii() or not n.isdecimal() for n in numbers):
                    raise ValueError
                values[key] = [int(n) for n in numbers]
                if sum(values[key]) != 1000:
                    raise ValueError
            elif key == "pv":
                if not words or len(words) > 256:
                    raise ValueError
                variation = board.copy(stack=False)
                for uci in words:
                    move = variation.parse_uci(uci)
                    if not move or move.uci() != uci or variation.is_game_over():
                        raise ValueError
                    variation.push(move)
                terminal = variation.outcome()
                pv_plies = len(words)
                values[key] = True
                words = []
            else:
                # Includes bounds, strings and alternate/current-move variations.
                raise ValueError
        if (
            values.get("depth", 0) < 1
            or "score" not in values
            or "pv" not in values
            or values.get("multipv", 1) != 1
            or values["score"] == ("mate", 0)
        ):
            raise ValueError
        if terminal is not None:
            kind, number = values["score"]
            if terminal.winner is None:
                if kind != "cp" or number != 0:
                    raise ValueError
            elif (
                kind != "mate"
                or (number > 0) != (terminal.winner == board.turn)
                or abs(number) != (pv_plies + 1) // 2
            ):
                raise ValueError
        info = chess.engine._parse_uci_info(text[5:], board)
        if not {"score", "pv", "depth"} <= info.keys():
            raise ValueError
        return info
    except (ValueError, IndexError, OverflowError) as exc:
        raise ValueError("The engine did not return an exact legal principal variation.") from exc


class Ledger:
    """API called through Chaquopy. Hardware commands are journalled only after success."""

    def __init__(self, database):
        self.store = Store(Path(database))
        self.rec = Recorder(self.store)
        self.opened = self.stream = self.poll = self.last_full = None
        self.closed_uid = cursor(self.store.db)
        self.latest = None
        self._ending = None
        self._live_ending = None
        self._live_score = ("stopped", None, "*")
        self._live_key = None
        self._live_json = encode({"phase": "stopped", "moves": [], "result": "*"})
        self._san_key = None
        self._san = []
        self._review_run = None
        self._example_report = None
        self.session = self.store.setting("phone_session")
        if self.session and self.session["state"] == "active":
            # A previous process exited without closing USB. Don't count the time away.
            self.session["state"] = "interrupted"

    def close(self):
        self._review_run = None
        self.store.close()

    def power(self, event, elapsed, level, plugged):
        """Observe the whole phone. Do not infer USB current or battery life."""
        if event not in {"start", "sample", "stop", "lost"}:
            raise ValueError("Unknown USB session event.")
        level = level if 0 <= level <= 100 else None
        if event == "start":
            self.session = {
                "state": "active",
                "started": utc(),
                "seconds": 0,
                "start": level,
                "external": False,
            }
        elif not self.session or self.session["state"] != "active":
            return
        item = self.session
        item["seconds"] = max(item["seconds"], int(elapsed))
        item["last"] = level
        item["external"] = item["external"] or bool(plugged)
        if event in {"stop", "lost"}:
            item["state"] = "closed" if event == "stop" else "disconnected"
        game_id = self.rec.game["id"] if self.rec.game else None
        with self.store.transaction():
            self.store.event(
                "phone_power",
                game_id,
                action=event,
                seconds=item["seconds"],
                percent=level,
                external=bool(plugged),
            )
            self.store.set_setting("phone_session", item)

    def connect(self):
        self._review_run = None
        self._ending = None
        self._live_ending = None
        self.rec.status("connected", "USB open. Waiting for a fresh position.")
        self.opened = self.last_full = time.monotonic()
        self.stream = self.poll = None

    def disconnect(self, reason=""):
        self.rec.status("disconnected" if reason else "stopped", reason or "USB recording stopped.")
        self.opened = self.stream = self.poll = self.last_full = None

    def sent(self, command):
        if self.opened is None or command not in (VERSION, FIELDS, DUMP):
            raise ValueError("Unexpected USB command.")
        self.rec.sent(bytes([command]))
        now = time.monotonic()
        if command == FIELDS:
            self.stream = now
        elif command == DUMP:
            self.rec.dump_request.clear()
            self.poll = now

    def receive(self, data):
        # Java byte[] becomes a signed jarray. bytes(memoryview(...)) retains all 8 bits.
        if self.rec.feed(bytes(memoryview(data))):
            self.last_full = time.monotonic()

    def step(self):
        """0 means wait. -1 requires a fresh handshake. Never settle stale observations."""
        if self.opened is None:
            return 0
        now = time.monotonic()
        if now - self.last_full >= STALE:
            return -1
        self.rec.tick(now=now)
        if self.stream is None:
            return FIELDS if now - self.opened >= 0.15 else 0
        if self.poll is None:
            return DUMP if now - self.stream >= 0.65 else 0
        interval = 0.25 if self.rec.dump_request.is_set() else 3.0
        return DUMP if now - self.poll >= interval else 0

    def _line(self):
        game = self.rec.game
        if not game:
            self._san_key = None
            return []
        key = (game["uid"], game["revision"])
        if self._san_key != key:
            # Last six half moves only. Avoid replaying long games on the USB worker.
            board = self.rec.board.copy(stack=6)
            tail = []
            while board.move_stack:
                move = board.pop()
                tail.append(board.san(move))
            self._san = tail[::-1]
            self._san_key = key
        return self._san

    def _update_live(self, state, game):
        """Publish only the recorder's committed score, never a sensor proposal.

        Called on the journal worker by state(). Keep one current line and one
        ending, and serialize again only when this public snapshot changes.
        """
        phase, result, score = state["phase"], "*", game
        ending = self._live_ending
        if ending and (phase not in {"setup", "saved"} or ending[0] != state["cells"]):
            self._live_ending = ending = None
        if self.opened is None or state["link"] != "connected":
            phase, score = "stopped", None
        elif ending and (
            ending[1]["flags"]
            or ending[1]["draft"]
            or (
                state["confirmed_layout"]
                and state["dump_age"] is not None
                and 0 <= state["dump_age"] <= 5
            )
        ):
            score = ending[1]
            phase = "attention" if score["flags"] or score.get("draft") else "saved"
            if phase == "saved":
                result = score["result"]
        elif (
            self.rec.issue
            or self.rec.draft
            or (self.rec.uncertain and not state["resetting"])
            or (game and game["flags"])
            or (game and (state["dump_age"] is None or state["dump_age"] > 5))
        ):
            phase = "attention"
        elif game and phase in {"setup", "checking", "syncing", "ready"}:
            phase = "recording"

        # A piece in the air isn't a correction. Let the recorder's settle timer
        # raise an issue and leave a confirmed line visible in the meantime.
        if score and score["start_fen"] != chess.STARTING_FEN:
            phase, score, result = "attention", None, "*"
        self._live_score = phase, score, result

    def live(self):
        """Called on the journal worker after state(), only for a paired live display."""
        phase, score, result = self._live_score
        key = (phase, (score["uid"], score["revision"]) if score else None, result)
        if self._live_key != key:
            moves = score["moves"] if score else []
            self._live_json = encode({"phase": phase, "moves": moves, "result": result})
            self._live_key = key
        return self._live_json

    def state(self):
        r = self.rec.state()
        game = self.rec.game
        if self.latest != self.rec.last_game_id:
            self.latest = self.rec.last_game_id
            self.closed_uid = cursor(self.store.db)
            self._ending = None
            self._live_ending = None
            if self.latest and r["phase"] == "setup":
                saved = self.store.get(self.latest)
                # Retain only the score fields needed by the mirror. Result
                # gestures legitimately end on a layout different from the score.
                self._live_ending = (
                    r["cells"],
                    {
                        **{
                            k: saved[k] for k in ("uid", "revision", "start_fen", "moves", "result")
                        },
                        "flags": bool(saved["flags"]),
                        "draft": bool(saved.get("draft")),
                    },
                )
                if (
                    (
                        saved["termination"] == "king gesture"
                        or r["cells"] == cells_for(self.rec.board)
                    )
                    and not saved.get("draft")
                    and not saved["flags"]
                ):
                    self._ending = (r["cells"], saved["result"])
        # Board updates can arrive between screen refreshes. A lifted and
        # replaced piece ends the acknowledgement even if the layout matches.
        if r["version"] != self.rec.last_finish_version:
            self._ending = None
            self._live_ending = None
        # Leave a positive acknowledgement until the players start clearing the
        # board. A later setup, even of the same position, is a new observation.
        if self._ending:
            if r["phase"] != "setup" or self._ending[0] != r["cells"]:
                self._ending = None
            elif r["confirmed_layout"] and r["dump_age"] is not None and 0 <= r["dump_age"] <= 5:
                r["phase"] = "saved"
                r["saved_result"] = self._ending[1]
        if r["phase"] == "setup":
            r["setup"] = setup_hint(r["cells"], r["rotated"])
        if r["phase"] == "ready" and (
            not r["confirmed_layout"]
            or r["cells"] != START
            or r["draft"]
            or r["dump_age"] is None
            or not 0 <= r["dump_age"] <= 5
        ):
            r["phase"] = "checking"
        players = self.store.setting("players", DEFAULTS)
        r.update(
            players={k: game[k] for k in DEFAULTS} if game else players,
            revision=game["revision"] if game else 0,
            flags=game["flags"] if game else [],
            plies=len(game["moves"]) if game else 0,
            line=self._line(),
            last_move=game["moves"][-1] if game else "",
            pending=bool(self.rec.candidate or self.store.setting("opening")),
            confirmed=self.rec.reading_number,
            counts=self.store.counts(),
            session=self.session,
            closed=self.closed_uid,
            library=self.store.setting("library_revision", 0),
        )
        self._update_live(r, game)
        return encode(r)

    def _change(self, op, data):
        if op == "players":
            if self.rec.game or self.rec.draft or self.store.setting("opening"):
                raise ValueError("Set the players before the first move.")
            with self.store.transaction():
                self.store.set_setting("players", _players(data))
                self.store.event("defaults")
            return True
        if op == "finish":
            return self.rec.finish(
                data.get("game_id"),
                data["result"],
                data["revision"],
                draft_key=data.get("draft_key"),
            )
        if op in {"resume", "repair"}:
            s = self.rec.state()
            if (
                s["link"] != "connected"
                or not s["confirmed_layout"]
                or s["dump_age"] is None
                or not 0 <= s["dump_age"] <= 5
                or data.get("draft_key") != s["draft_key"]
            ):
                raise ValueError("Wait for a fresh full reading and check the position again.")
            moves = data["moves"].split()
            if op == "resume":
                return self.rec.resume(data["cells"], moves)
            if type(data["rollback"]) is not int:
                raise ValueError("Use a whole number of half-moves.")
            self.rec.repair(
                data.get("game_id"), data["revision"], data["cells"], data["rollback"], moves
            )
            return True
        raise ValueError("Unknown command.")

    def _review_allowed(self):
        if (
            self.opened is not None
            or self.rec.link == "connected"
            or self.rec.game
            or self.rec.draft
            or self.rec.candidate
            or self.rec.source_error
            or self.rec.issue
            or self.rec.uncertain
            or self.rec.match
            or _pending(self.store.db)
        ):
            self._review_run = None
            raise ValueError("Disconnect the board and resolve all recordings before review.")

    def _review_game(self, ident):
        game = _example() if ident == 0 else self.store.get(ident)
        if game.get("live") or game.get("draft") or game.get("flags") or not game["moves"]:
            raise ValueError("Review needs a closed, unflagged game with recorded moves.")
        return game

    @staticmethod
    def _review_key(game):
        # A completed report belongs to these exact immutable score contents.
        return tuple(
            encode(game.get(key))
            for key in ("uid", "revision", "start_fen", "moves", "live", "flags", "result")
        )

    def _review(self, data):
        from dgtledger.analysis import _position, _validate

        ident, mode = data.get("id"), data.get("mode")
        if type(ident) is not int or not 0 <= ident < 2**63:
            raise ValueError("Use a valid whole-number game ID.")
        if mode not in {"load", "start", "step", "cancel"}:
            raise ValueError("Unknown review action.")
        if mode == "cancel":
            run = self._review_run
            if run is not None:
                if run["id"] != ident or data.get("token") != run["token"]:
                    raise ValueError("This review is no longer active.")
                self._review_run = None
            return {}
        self._review_allowed()
        game = self._review_game(ident)
        key = self._review_key(game)
        if mode == "load":
            report = self._example_report if ident == 0 else self.store.analysis(ident)
            # Imported/older libraries may contain a partial or unrecognized report.
            # Show only a complete sequence; a new run replaces it only at completion.
            if report is not None and (
                not isinstance(report, dict)
                or not isinstance(report.get("engine"), str)
                or not isinstance(report.get("positions"), list)
                or len(report["positions"]) != len(game["moves"]) + 1
                or any(
                    not isinstance(position, dict)
                    or position.get("ply") != ply
                    or not {"cp", "mate", "best", "line", "result"} <= position.keys()
                    for ply, position in enumerate(report["positions"])
                )
            ):
                report = None
            return {"report": report}
        if mode == "start":
            board = _validate(game["start_fen"], game["moves"])
            self._review_run = {
                "id": ident,
                "key": key,
                "token": secrets.token_urlsafe(24),
                "board": board.root(),
                "moves": list(board.move_stack),
                "positions": [],
            }
            return {"token": self._review_run["token"], "next": 0, "total": len(game["moves"]) + 1}
        run = self._review_run
        if (
            run is None
            or run["id"] != ident
            or data.get("token") != run["token"]
            or run["key"] != key
        ):
            raise ValueError("This review is no longer active. Start again.")
        ply = data.get("ply")
        if type(ply) is not int or ply != len(run["positions"]):
            raise ValueError("Review positions must arrive in order.")
        board = run["board"]
        info = _review_info(data.get("info"), board)
        positions = run["positions"]
        position = _position(board, None, info, positions[-1] if positions else None)
        positions.append(position)
        total = len(run["moves"]) + 1
        if len(positions) < total:
            board.push(run["moves"][ply])
            if outcome := board.outcome():
                positions.append(_position(board, outcome, {}, positions[-1]))
        if len(positions) == total:
            report = {"engine": "Stockfish.js 19 Lite", "positions": positions}
            if ident == 0:
                self._example_report = report
            else:
                with self.store.transaction():
                    if self._review_key(self._review_game(ident)) != run["key"]:
                        self._review_run = None
                        raise ValueError("The game changed. Start review again.")
                    self.store.put_analysis(ident, report)
            self._review_run = None
            return {"report": report}
        return {"next": len(positions), "total": total}

    def command(self, text):
        """A narrow UI boundary. No caller-supplied file names, arbitrary SQL or USB commands."""
        try:
            body = json.loads(text)
            op = body["op"]
            if op == "games":
                value = self.store.listing(limit=40, before=body.get("before"))
            elif op == "game":
                value = _example() if body["id"] == 0 else _score(self.store.get(body["id"]))
            elif op == "pgn":
                game = self.store.get(body["id"])
                if game["live"] or game.get("draft"):
                    raise ValueError("Resolve and finish the game before exporting PGN.")
                report = None
                if body.get("analysed") is True:
                    report = self._review({"mode": "load", "id": body["id"]})["report"]
                    if not report:
                        raise ValueError("Complete this game’s analysis first.")
                value = export_pgn(game, report)
            elif op == "review":
                value = self._review(body)
            else:
                value = self._change(op, body)
            return encode({"value": value})
        except (KeyError, TypeError, AttributeError, OverflowError):
            return encode({"error": "Check the supplied values and try again."})
        except (ValueError, LookupError) as exc:
            return encode({"error": str(exc)})
