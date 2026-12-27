"""DGT capture state machine. Every byte is journalled, including uncertain readings."""

import sqlite3
import threading
import time
from contextlib import contextmanager

import chess

from .clock import read_clock
from .drafts import MAX_SUFFIX, extend
from .gestures import GestureTracker
from .notation import correction_move
from .protocol import Decoder, dump_to_cells, update_cells
from .reconcile import cells_for, classify, orient, towards_start
from .store import DEFAULTS, Store, new_game, utc

START = cells_for(chess.Board())
RESULTS = ("*", "1-0", "0-1", "1/2-1/2")
SETTLE = 0.45
RESET_DELAY = 1.60
RESET_GRACE = 4.0
CLOCK_WARNING = "Recorder times may be inaccurate. Check the date in Game details after play."


def board_for(game):
    board = chess.Board(game["start_fen"])
    for move in game["moves"]:
        board.push_uci(move)
    return board


def _continued_move(board, prior, move):
    """Does a legal replacement explain a short stop during the same move?"""
    if prior.from_square == move.from_square:
        # A pawn returning from e5 to e7 can briefly report e6. A contact
        # on the return path is not evidence of a change to the score.
        return not (
            chess.between(prior.from_square, prior.to_square) & chess.BB_SQUARES[move.to_square]
        )
    if not board.is_castling(move):
        return False
    # Castling is scored as a king move. A rook may first pause on g, b
    # or c while sliding from the corresponding corner to f or d.
    file = 7 if board.is_kingside_castling(move) else 0
    corner = chess.square(file, chess.square_rank(move.from_square))
    destination = (move.from_square + move.to_square) // 2
    return prior.from_square == corner and bool(
        chess.between(corner, destination) & chess.BB_SQUARES[prior.to_square]
    )


def describe_game(game):
    b = chess.Board(game["start_fen"])
    positions = [{"cells": cells_for(b), "fen": b.fen(), "san": "", "uci": ""}]
    for uci in game["moves"]:
        move = b.parse_uci(uci)
        san = b.san(move)
        b.push(move)
        positions.append({"cells": cells_for(b), "fen": b.fen(), "san": san, "uci": uci})
    return {**game, "positions": positions}


class Recorder:
    def __init__(self, store: Store, source="board"):
        self.store = store
        self.source = source
        self.decoder = Decoder()
        self._partial_since = 0.0
        self.gesture = GestureTracker()
        self.dump_request = threading.Event()
        self.game = store.active()
        self.board = board_for(self.game) if self.game else chess.Board()
        self.rotated = bool(self.game and self.game["rotated"])
        self.armed = bool(self.game)
        self.link = "stopped"
        self.message = "Connect the USB board to begin."
        self.firmware = None
        self.clock = None
        self._clock_origin = None
        self.raw = None
        self.physical = None
        self.change_at = 0.0
        self.accept_after = 0.0
        self.startup = False
        self.awaiting_poll = False
        self.requested = False
        self.candidate = None
        self.match = None
        self.issue = None
        self.version = 0
        self.last_dump = None
        self.reading_number = 0
        self.link_epoch = 0
        self.last_read = None
        self.bad_frames = 0
        self.last_game_id = None
        self.last_finish_version = None
        self.last_reset = False
        self._return_layout = None
        self._return_conflict = False
        self.resetting = False
        self.source_error = None
        self.uncertain = False
        self.draft = store.setting("draft")
        self.confirmed_layout = False
        self.sampled = False
        self.last_move_at = None
        self.recovered = False
        self.interrupted_cells = None
        self.unsettled_cells = None
        self.returned_candidate = None
        self.tail = store.setting("tail") if self.game else None
        if self.tail and (
            self.tail["uid"] != self.game["uid"] or self.tail["ply"] != len(self.game["moves"])
        ):
            self.tail = None
        if self.game:
            with self._transaction():
                self._gap("Recorder restarted with a game open")

    @contextmanager
    def _transaction(self):
        with self.store.lock:
            if self.source_error:
                raise RuntimeError(self.source_error)
            try:
                with self.store.transaction():
                    yield
                    self._check_clock()
            except (sqlite3.Error, OSError):
                self.source_error = (
                    "Storage error. Recording has stopped. Check disk space and restart."
                )
                self.link = "stopped"
                self.armed = False
                self.game = None
                self.board = chess.Board()
                self._clear_pending()
                raise

    def _check_clock(self):
        """Flag a wall-clock step during play, without changing any observations."""
        if not (self.game or self.candidate or self.draft or self.match or self.recovered):
            self._clock_origin = None
            return
        # Both clocks advance during play. Compare their difference only within
        # this process and game. An offline boot may synchronise after a move.
        origin = time.time() - time.monotonic()
        if self._clock_origin is None:
            self._clock_origin = origin
            return
        delta = origin - self._clock_origin
        if self.game and abs(delta) > 300 and CLOCK_WARNING not in self.game["flags"]:
            self._flag(CLOCK_WARNING)
            self._event("check_recorder_time", seconds=round(delta))

    @property
    def game_id(self):
        return self.game["id"] if self.game else None

    def _event(self, kind, **detail):
        self.store.event(kind, self.game_id, **detail)
        self.version += 1

    def _gap(self, reason):
        if self.game:
            self._event("gap", reason=reason)
            self._flag("Gap in sensor data")

    def _flag(self, flag):
        if self.game and flag not in self.game["flags"]:
            self.game["flags"].append(flag)
            self.store.save(self.game)

    def _forget_tail(self):
        if self.tail:
            self.store.set_setting("tail", None)
            self.tail = None

    def _clear_pending(self, *, preserve_evidence=False):
        if (
            not preserve_evidence
            and not self.game
            and not self.source_error
            and self.store.setting("opening")
        ):
            self.store.set_setting("opening", None)
        if not preserve_evidence and not self.source_error:
            self._forget_tail()
        self.match = self.candidate = None
        self._return_layout = None
        self._return_conflict = False
        self.resetting = False
        self.interrupted_cells = None
        self.unsettled_cells = None
        self.returned_candidate = None
        self.issue = None
        self.requested = False

    def _resync(self):
        self.link_epoch += 1
        self.raw = self.physical = None
        self.last_dump = None
        self.confirmed_layout = False
        self.clock = None
        self.gesture.reset()
        self.candidate = None
        self._clear_pending(preserve_evidence=True)
        self.last_move_at = None
        opening = self.store.setting("opening") if not self.game else None
        self.armed = bool(self.game or opening or self.draft)
        if self.draft:
            self.rotated = self.draft["rotated"]
            self.uncertain = True
        self.recovered = bool(opening)
        if opening:
            self.rotated = opening["rotated"]
            self.interrupted_cells = opening.get("cells")
            if opening["uci"]:
                self.candidate = (opening["uci"], time.monotonic(), opening["at"], None)
            self._event("gap", reason="Opening interrupted. Awaiting fresh position.")

    def status(self, code, message, *, now=None):
        now = time.monotonic() if now is None else now
        with self._transaction():
            if self.link == "connected":
                self._gap(message)
            for frame in self.decoder.finish():
                self.bad_frames += 1
                self._event("invalid", reason=frame.error, now=now)
            self._resync()
            self.link, self.message = code, message
            self.firmware = None
            self.accept_after = now + 0.5
            self.startup = True
            self.dump_request.clear()
            self._event("connection", code=code, message=message, now=now)

    def sent(self, message: bytes):
        """Record each completed host command, including the first board request."""
        with self._transaction():
            self.store.event("sent", self.game_id, hex=message.hex())
            if message in (b"\x44", b"\x4d") and self.raw is None:
                self.awaiting_poll = True
            elif message == b"\x42" and self.awaiting_poll:
                self.awaiting_poll = False
                self.startup = True

    def feed(self, data: bytes, *, now=None) -> bool:
        """Return true only for a complete, usable board refresh in this read."""
        now = time.monotonic() if now is None else now
        if not data:
            return False
        refreshed = False
        with self._transaction():
            self.store.chunk(data, self.game_id, now)
            self.last_read = now
            if self.startup and now >= self.accept_after and not self.awaiting_poll:
                # A stale frame can straddle the startup interval. Keep its
                # bytes in the log but never mistake it for a fresh response.
                self.decoder.finish()
                self.startup = False
            # Only the first frame can straddle an earlier read. Date a valid
            # dump from its first byte so a delayed tail cannot prove freshness.
            first_at = self._partial_since if self.decoder.incomplete else now
            frames = self.decoder.feed(data)
            self._partial_since = now if frames else first_at
            for index, frame in enumerate(frames):
                if frame.kind == "version":
                    self.firmware = f"{frame.payload[0]}.{frame.payload[1]:02d}"
                if self.startup or now < self.accept_after or self.link != "connected":
                    continue
                try:
                    if frame.kind == "dump":
                        self.raw = dump_to_cells(frame.payload)
                        self.last_dump = first_at if index == 0 else now
                        self.reading_number += 1
                        self.confirmed_layout = True
                        refreshed = True
                    elif frame.kind == "field" and self.raw is not None:
                        changed = update_cells(self.raw, frame.payload)
                        if changed != self.raw:
                            self.confirmed_layout = False
                        self.raw = changed
                    elif frame.kind == "clock":
                        self.clock = read_clock(frame.payload)
                    elif frame.kind == "invalid":
                        raise ValueError(frame.error)
                except ValueError as exc:
                    refreshed = False
                    self.bad_frames += 1
                    self._event("invalid", reason=str(exc), now=now)
                    if self.raw is not None:
                        self._gap("Malformed input. Waiting for a fresh board.")
                    self._resync()
                    self.dump_request.set()
                else:
                    if frame.kind in ("dump", "field") and self.raw:
                        self._observe(now)
                        # A reset or king lift can interrupt the quiet period.
                        # Only a full frame can support a multi-ply proposal.
                        if (
                            frame.kind == "dump"
                            and (self.game or self.draft)
                            and not self.sampled
                            and self.match
                            and self.match.kind == "unresolved"
                            and "K" in self.physical
                            and "k" in self.physical
                        ):
                            self.unsettled_cells = self.physical
                        # A whole unsettled opening may have arrived between
                        # two tick calls. Save the first full layout with the
                        # raw read. It remains unconfirmed across restarts.
                        if (
                            frame.kind == "dump"
                            and not self.game
                            and not self.draft
                            and not self.candidate
                            and self.match
                            and self.match.kind == "unresolved"
                        ):
                            opening = self.store.setting("opening")
                            if opening and not opening.get("cells"):
                                self.store.set_setting(
                                    "opening", {**opening, "cells": self.physical}
                                )

        return refreshed

    def _propose(self, uci, now):
        # Keep the witnessed layout with its raw read, including a reply that
        # arrived in the same read as the preceding move. A session boundary
        # invalidates the live candidate and its timer. Only a fresh matching
        # position can use the original observation when settling again.
        if not self.candidate and self.tail and self.tail["uci"] == uci:
            observed, clock = self.tail["at"], self.tail["clock"]
        else:
            opening = self.recovered and self.candidate and self.candidate[0] == uci
            observed, clock = self.candidate[2] if opening else utc(), self.clock
        self.candidate = (uci, now, observed, clock)
        if self.game:
            self.tail = {
                "uid": self.game["uid"],
                "ply": len(self.game["moves"]),
                "uci": uci,
                "at": observed,
                "clock": clock,
            }
            self.store.set_setting("tail", self.tail)
        else:
            self.store.set_setting("opening", {"uci": uci, "at": observed, "rotated": self.rotated})

    def _observe(self, now):
        if self.raw in (START, START[::-1]) and (
            not self.armed or not (self.game or self.candidate or self.draft or self.uncertain)
        ):
            self.rotated = self.raw != START
        cells = orient(self.raw, self.rotated)
        if self.physical == cells:
            return
        if self.returned_candidate and now - self.change_at > RESET_DELAY:
            self.returned_candidate = None
        self.physical = cells
        self.resetting = False
        self.version += 1
        self.change_at = now
        self.sampled = False
        self.requested = False
        self.issue = None
        if not self.armed:
            if cells == START:
                self._arm(now)
            return

        # The opening layout arrives before its first candidate or draft exists.
        # Let it establish the gesture origin, but ignore lifts during setup.
        if self.game or self.candidate or self.draft or ("K" in cells and "k" in cells):
            signal = self.gesture.observe(cells, now)
            if signal:
                self._result_signal(signal)
                return
            if self.gesture.pending:
                self.match = None
                return

        match = classify(self.board, cells)
        if self.draft:
            # A new legal-looking position could be a takeback or a repetition
            # of a position in a different history. Retain the draft until a
            # person confirms a line or the pieces are reset.
            if cells == self.draft["cells"]:
                self.unsettled_cells = None
            match.kind = "reset" if self.raw in (START, START[::-1]) else "unresolved"
            self.match = match
            return
        if match.kind == "same":
            # Returning the last piece first can be either a cancelled
            # adjustment or the start of resetting the board.
            returned = self.candidate if self.game else None
            self._clear_pending()
            self.returned_candidate = returned
            self._clear_draft()
            self.uncertain = self.recovered = False
            return
        if match.kind in ("move", "castle_pending"):
            self.returned_candidate = None
            self.unsettled_cells = None
            self._propose(match.uci, now)
        elif self.candidate:
            # A complete, observed legal response proves the preceding position,
            # even when several lifts and drops arrive in one read. A sliding piece
            # that visits several legal squares merely replaces the proposal above.
            after = self.board.copy()
            after.push_uci(self.candidate[0])
            reply = classify(after, cells)
            if reply.kind in ("move", "castle_pending"):
                self._commit(*self.candidate, cause="observed reply")
                if not self.armed:
                    return
                self._propose(reply.uci, now)
                match = reply
                self.gesture.observe(cells, now)
        elif (
            match.kind == "unresolved"
            and self.game
            and self.last_move_at is not None
            and 0 <= now - self.last_move_at <= 3.0
        ):
            # A slow slide can settle on a legal square and then continue.
            # Require a complete legal replacement before any reply.
            # Keep the original in the audit.
            previous = self.board.copy()
            prior = previous.pop()
            alternative = classify(previous, cells)
            move = chess.Move.from_uci(alternative.uci) if alternative.kind == "move" else None
            if move and _continued_move(previous, prior, move):
                self._event(
                    "adjustment", previous=prior.uci(), replacement=alternative.uci, now=now
                )
                self._flag("Verify adjusted move")
                self.board = previous
                self.game["moves"].pop()
                self.game["times"].pop()
                cause = "completed castle" if previous.is_castling(move) else "same piece continued"
                self._commit(alternative.uci, now, utc(), self.clock, cause=cause)
                return
        if self.raw in (START, START[::-1]) and match.kind not in ("move", "castle_pending"):
            match.kind = "reset"
        if (
            not self.game
            and not self.candidate
            and match.kind == "unresolved"
            and not self.store.setting("opening")
        ):
            # Persist evidence that play began from a witnessed start even if
            # the USB link disappears before the quiet interval has elapsed.
            self.store.set_setting("opening", {"uci": None, "at": utc(), "rotated": self.rotated})
        self.match = match

    def _arm(self, now):
        self._clock_origin = None
        self._clear_pending()
        self._clear_draft()
        self.armed = True
        self.recovered = self.uncertain = False
        self.last_move_at = None
        self.board = chess.Board()
        self.gesture.reset()
        self.gesture.observe(START, now)
        self._event("ready", rotated=self.rotated, now=now)

    def _clear_draft(self):
        if self.draft:
            self.store.set_setting("draft", None)
            self.draft = None

    def _sample_draft(self, now):
        self.sampled = True
        # A move seen just before an interruption can explain two further
        # plies at the next full reading. Keep that history for review only.
        pending = self.candidate[0] if self.candidate else None
        if not pending and self.tail:
            pending = self.tail["uci"]
        draft = extend(self.board, self.physical, self.draft, self.rotated, pending)
        if not self.draft and self.interrupted_cells and self.interrupted_cells != self.physical:
            earlier = extend(self.board, self.interrupted_cells, None, self.rotated)
            if earlier:
                later = extend(self.board, self.physical, earlier, self.rotated)
                if later is not earlier:
                    for option in (draft or {}).get("paths", []):
                        if option not in later["paths"]:
                            later["paths"].append(option)
                    if len(later["paths"]) <= 8:
                        draft = later
        if draft is not None and draft is not self.draft:
            with self._transaction():
                if not self.game and (opening := self.store.setting("opening")):
                    draft["started"] = opening["at"]
                    self.store.set_setting("opening", None)
                self._forget_tail()
                self.candidate = None
                self.returned_candidate = None
                self.interrupted_cells = None
                self.unsettled_cells = None
                self.draft = draft
                self.uncertain = True
                self.store.set_setting("draft", draft)
                self._event(
                    "draft", now=now, count=len(draft["paths"]), observations=draft["observations"]
                )

    def _terminal_slide(self):
        """Delay a terminal layout if the moving piece could still travel farther."""
        move = self.board.parse_uci(self.candidate[0])
        if self.board.is_capture(move) or self.board.piece_type_at(move.from_square) not in (
            chess.ROOK,
            chess.BISHOP,
            chess.QUEEN,
            chess.KING,  # Only a legal castle can carry a king past its first step.
        ):
            return False
        after = self.board.copy()
        after.push(move)
        if not after.is_game_over():
            return False
        # A legal continuation of the same ray has this destination between
        # the original source and another possible target.
        return any(
            chess.between(move.from_square, other.to_square) & chess.BB_SQUARES[move.to_square]
            for other in self.board.generate_legal_moves(chess.BB_SQUARES[move.from_square])
        )

    def _needs_result_refresh(self, now):
        if self.last_dump is None or now - self.last_dump > 4.0:
            return True
        # The connection can stay open while a board falls silent. At the
        # end of the hold require a matching dump and wait for any trailing
        # partial frame, which may already contain a king lift or correction.
        return self.gesture.hold_complete(now) and (
            not self.confirmed_layout
            or not self.gesture.hold_complete(self.last_dump)
            or self.decoder.incomplete
        )

    def _return_step(self):
        """Track settled changes consistent with returning the pieces.

        A lift by itself still deserves the ordinary warning if held.
        Restoring a piece to its home square gives the players time to
        finish setup. Offer an exact takeback immediately unless a pawn has
        also returned to its original rank, which suggests a possible reset.
        """
        if (
            self._return_conflict
            or not self.game
            or self.game["flags"]
            or self.draft
            or self.candidate
            or self.tail
            or self.returned_candidate
        ):
            return False
        score = cells_for(self.board)
        if not towards_start(self._return_layout or score, self.physical):
            return False
        self._return_layout = self.physical
        homes = "Pp" if self.match.kind == "takeback" else "PRNBQKprnbqk"
        return any(
            new == home and home in homes and old != home
            for old, new, home in zip(score, self.physical, START, strict=True)
        )

    def _corroborated_reset(self):
        # A missing pawn on its original rank cannot return through legal
        # play. A separate full reading after the last edit corroborates
        # setup even when the players start the next game quickly.
        pawn_ranks = chess.BB_RANK_2 | chess.BB_RANK_7
        return (
            self.game is not None
            and not self.draft
            and not self.candidate
            and not self.tail
            and not self.returned_candidate
            and not self._return_conflict
            and not self.game["flags"]
            and self.last_dump is not None
            and self.last_dump - self.change_at >= 0.25
            and (self.board.pawns & pawn_ranks) != pawn_ranks
        )

    def _reset_board(self, now):
        if self.game or self.draft:
            # Only the intermediate return itself has been explained. Keep
            # every actual flag, gap and possible uncommitted final move.
            if self._return_layout and not self._return_conflict and not self.draft:
                self.uncertain = False
            self._finish("*", "pieces reset")
        self.rotated = self.raw != START
        self.physical = START
        self._arm(now)

    def tick(self, *, now=None):
        now = time.monotonic() if now is None else now
        with self.store.lock:
            if not self.armed or not self.physical or self.link != "connected":
                return
            quiet = now - self.change_at
            if self.gesture.pending:
                if self._needs_result_refresh(now):
                    self.dump_request.set()
                    return
                if result := self.gesture.observe(self.physical, now):
                    with self._transaction():
                        self._result_signal(result)
                    return
                if self.gesture.pending:
                    return
                self.match = classify(self.board, self.physical)
            if self.match is None:
                return
            if quiet >= 0.25 and not self.requested:
                self.dump_request.set()
                self.requested = True
            if quiet < SETTLE:
                return
            # The buffered frame may already contain a lift or a different
            # destination. Its missing tail cannot establish a quiet board,
            # especially when committing this position would end the game.
            if self.decoder.incomplete:
                self.dump_request.set()
                return
            kind = self.match.kind
            if kind == "reset" and self.draft and not self.sampled and self.confirmed_layout:
                # A legal knight return can give the initial placement again.
                # Give an exact continuation priority over a reset.
                self._sample_draft(now)
                if self.draft["cells"] == self.physical:
                    kind = self.match.kind = "unresolved"
            if kind == "unresolved" and not self.sampled and self.confirmed_layout:
                self._sample_draft(now)
            if self.issue:
                return
            if kind == "move" and self.candidate and quiet < 3.0 and self._terminal_slide():
                return
            if kind == "reset":
                self.resetting = bool(self.game and not self._return_conflict and not self.draft)
                if quiet < RESET_DELAY and not self._corroborated_reset():
                    return
                # A partial report can already contain the next square change.
                if (
                    not self.confirmed_layout
                    or self.decoder.incomplete
                    or self.last_dump is None
                    or not 0 <= now - self.last_dump <= 4.0
                ):
                    self.dump_request.set()
                    return
            if kind in ("takeback", "unresolved"):
                self.resetting = self._return_step()
                if self.resetting and quiet < RESET_GRACE:
                    return
                if kind == "unresolved" and quiet < 1.2:
                    return
            with self._transaction():
                if kind == "move" and self.candidate:
                    self._commit(*self.candidate, cause="settled")
                elif kind == "reset":
                    self._reset_board(now)
                elif kind != "same":
                    self.resetting = False
                    if self._return_layout != self.physical:
                        self._return_conflict = True
                    self.uncertain = True
                    self.issue = {
                        "kind": kind,
                        "squares": self.match.differences,
                        "plies": self.match.plies,
                        "uci": self.match.uci,
                    }
                    self._event("attention", issue=self.issue, cells=self.physical, now=now)

    def _commit(self, uci, now, observed_at, clock, cause, *, started=None):
        move = self.board.parse_uci(uci)
        self._clear_draft()
        if not self.game:
            self.last_reset = False
            self.store.set_setting("opening", None)
            game = new_game(
                self.source,
                **self.store.setting("players", DEFAULTS),
                rotated=self.rotated,
                started=started or observed_at,
                flags=["Opening supplied by the players"] if observed_at is None else [],
            )
            self.game = self.store.insert(game, live=True)
            self._event("started", rotated=self.rotated, firmware=self.firmware, now=now)
            if self.recovered:
                self._flag("Check opening after reconnect")
        self.last_move_at = now
        self.uncertain = self.recovered = False
        san = self.board.san(move)
        self.board.push(move)
        self.game["moves"].append(uci)
        self.game["times"].append({"at": observed_at, "clock": clock})
        self.store.save(self.game)
        self._event(
            "move",
            uci=uci,
            san=san,
            ply=len(self.game["moves"]),
            clock=clock,
            observed=observed_at,
            cause=cause,
            now=now,
        )
        self._clear_pending()
        self.gesture.reset()
        self.gesture.observe(cells_for(self.board), now)
        if outcome := self.board.outcome(claim_draw=False):
            self._finish(outcome.result(), outcome.termination.name.lower())

    def _result_signal(self, result):
        # The two kings can be picked up before the final ply has settled.
        # Preserve a witnessed legal tail only if it explains the other pieces.
        if self.candidate:
            after = self.board.copy()
            after.push_uci(self.candidate[0])
            # A player may clear all four central squares before signalling.
            if all(
                x == y or x in "kK" or y in "kK" or (i in {27, 28, 35, 36} and y == ".")
                for i, (x, y) in enumerate(zip(cells_for(after), self.physical, strict=True))
            ):
                self._commit(*self.candidate, cause="result observed")
            else:
                self._flag("Check the last move before the result")
        if self.game or self.draft:
            self._finish(result, "king gesture")

    def _retain_tail(self):
        """Keep plausible final layouts for review, never as confirmed moves."""
        reset = bool(self.match and self.match.kind == "reset")
        candidate = self.candidate or (self.returned_candidate if reset else None)
        if not candidate and not self.draft and self.tail:
            # The pieces may have been reset while the recorder was off.
            # Only retain this as a draft. Never restore a stale live move.
            candidate = (self.tail["uci"], None, self.tail["at"], self.tail["clock"])
        pending = candidate[0] if candidate else None
        if reset and self.last_move_at is not None and 0 <= self.change_at - self.last_move_at <= 3:
            # A knight placed back on its original square can be a valid
            # reply. Keep that score intact, but call attention to it.
            home = self.board.peek().to_square
            if START[chess.square_mirror(home)] == self.board.piece_at(home).symbol():
                self._flag("Check moves made while resetting the pieces")
        if reset and candidate:
            _, _, observed, clock = candidate
            self._event(
                "pending_at_reset",
                uci=pending,
                observed=observed,
                clock=clock,
                returned=candidate is self.returned_candidate,
            )
            self.uncertain = True
        draft = self.draft
        if self.unsettled_cells:
            draft = extend(self.board, self.unsettled_cells, draft, self.rotated, pending)
        if pending and not draft:
            # This complete legal layout was actually observed. It might
            # also have been a sliding piece or the start of packing up.
            after = self.board.copy(stack=False)
            after.push_uci(pending)
            draft = extend(self.board, cells_for(after), None, self.rotated)
        if draft and draft is not self.draft:
            self.draft = draft
            self.uncertain = True
            self._flag(
                "Check the last move before reset"
                if reset
                else "Check the last move before the result"
            )

    def _finish(self, result, reason):
        if result not in RESULTS or not (self.game or self.draft):
            raise ValueError("No game to finish or invalid result")
        if reason in ("pieces reset", "king gesture", "manual"):
            self._retain_tail()
        if self.draft:
            if not self.game:
                game = new_game(
                    self.source,
                    **self.store.setting("players", DEFAULTS),
                    rotated=self.rotated,
                    started=self.draft["started"],
                )
                self.game = self.store.insert(game, live=True)
            self.game["draft"] = {**self.draft, "reported_result": result}
            self._event("draft_saved", choices=len(self.draft["paths"]))
            self._flag("Check the reconstructed moves")
            self._clear_draft()
            result = "*"
        if self.uncertain or (reason == "manual" and (self.issue or self.match)):
            self._flag("Finished with an unresolved position")
        self._check_clock()  # The game is no longer active when this transaction exits.
        self.game.update(result=result, ended=utc(), live=False, termination=reason)
        self.store.save(self.game)
        self._event("finished", result=result, reason=reason)
        self.last_game_id = self.game_id
        self.last_finish_version = self.version
        self.last_reset = reason == "pieces reset"
        self.game = None
        self.armed = False
        self.gesture.reset()
        self._clear_pending()
        self.store.set_setting("opening", None)
        if reason != "pieces reset" and self.raw in (START, START[::-1]):
            self.rotated = self.raw != START
            self.physical = START
            self._arm(time.monotonic())

    def draft_key(self):
        if self.draft:
            return f"{self.draft['started']}:{self.draft['observations']}"
        return None

    def finish(self, game_id, result, revision, *, draft_key=None):
        with self._transaction():
            if draft_key != self.draft_key():
                raise ValueError("The game changed. Check the latest draft.")
            if not (self.draft and not self.game and game_id is None and revision == 0):
                self._check(game_id, revision)
            if self.match and self.match.kind in ("move", "castle_pending"):
                raise ValueError("A move is still pending. Wait for it to settle or confirm it.")
            self._finish(result, "manual")
            return self.last_game_id

    def _check(self, game_id, revision):
        if not self.game or self.game_id != game_id or revision != self.game["revision"]:
            raise ValueError("The game changed. Check the latest position.")

    def resume(self, cells, moves):
        """Adopt a score supplied by the players only if the entire layout agrees."""
        if not 1 <= len(moves) <= MAX_SUFFIX:
            raise ValueError(f"Supply the score from move one, up to {MAX_SUFFIX} half-moves.")
        b = chess.Board()
        for text in moves:
            if b.is_game_over():
                raise ValueError("Moves continue after the end of the game.")
            move = correction_move(b, text)
            if not move or not b.is_legal(move):
                raise ValueError("Each move must be legal.")
            b.push(move)
        if b.is_game_over():
            raise ValueError("The score is complete. Import it from a PGN instead.")
        observed = cells_for(b)
        with self._transaction():
            if (
                self.armed
                or self.game
                or self.draft
                or self.link != "connected"
                or not self.raw
                or self.physical != cells
                or not self.confirmed_layout
                or self.store.setting("opening")
            ):
                raise ValueError("Wait for a fresh board reading and check the position again.")
            if self.raw not in (observed, observed[::-1]):
                raise ValueError("The score does not match the pieces on the board.")
            self.rotated = self.raw != observed
            self.physical = observed
            record = new_game(
                self.source,
                **self.store.setting("players", DEFAULTS),
                moves=[m.uci() for m in b.move_stack],
                times=[{"at": None, "clock": None} for _ in b.move_stack],
                rotated=self.rotated,
                flags=["Opening supplied by the players"],
            )
            self.game = self.store.insert(record, live=True)
            self.armed = True
            self._clear_pending()
            self.last_move_at = None
            self.recovered = self.uncertain = False
            self.board = b
            self.gesture.reset()
            self.gesture.observe(observed, time.monotonic())
            self._event("resumed", rotated=self.rotated, provided=record["moves"])
            return self.game_id

    def repair(self, game_id, revision, cells, rollback=0, moves=()):
        """Keep the discarded tail in events. Require exact physical agreement."""
        with self._transaction():
            if self.game:
                self._check(game_id, revision)
            elif game_id is not None or revision != 0 or not self.armed or not self.issue:
                raise ValueError("No interrupted opening to correct.")
            if not self.physical or self.physical != cells:
                raise ValueError("Sensor position changed. Check the board and try again.")
            if not 0 <= rollback <= len(self.board.move_stack) or len(moves) > MAX_SUFFIX:
                raise ValueError("Invalid correction length")
            b = self.board.copy()
            for _ in range(rollback):
                b.pop()
            additions = []
            for text in moves:
                if b.is_game_over():
                    raise ValueError("Game already ended before the last correction")
                move = correction_move(b, text)
                if not move or move not in b.legal_moves:
                    raise ValueError("Each move must be legal")
                additions.append(move.uci())
                b.push(move)
            if cells_for(b) != cells:
                raise ValueError("That correction does not match the pieces on the board.")
            if not b.move_stack:
                raise ValueError("Leave the pieces at the start to mark a new game.")
            # Preserve the opening's date before clearing its evidence. A
            # manually reconstructed line has no observed times per ply.
            started = None
            if not self.game:
                if self.draft:
                    started = self.draft["started"]
                elif opening := self.store.setting("opening"):
                    started = opening["at"]
            self._event(
                "correction",
                rollback=rollback,
                added=additions,
                previous=self.game["moves"][-rollback:] if rollback and self.game else [],
            )
            for _ in range(rollback):
                self.board.pop()
                self.game["moves"].pop()
                self.game["times"].pop()
            self._clear_pending()
            self._clear_draft()
            self.last_move_at = None
            self.uncertain = False
            self.gesture.reset()
            self.gesture.observe(cells, time.monotonic())
            if self.game:
                self.store.save(self.game)
            for uci in additions:
                self._commit(
                    uci,
                    time.monotonic(),
                    None,
                    None,
                    cause="manual correction",
                    started=started,
                )

    def state(self):
        with self.store.lock:
            phase = (
                "failed"
                if self.source_error
                else "offline"
                if self.link != "connected"
                else "syncing"
                if not self.physical
                else "result"
                if self.gesture.pending
                else "attention"
                if self.issue
                else "recording"
                if self.game
                else "ready"
                if self.armed
                else "setup"
            )
            return {
                "phase": phase,
                "link": self.link,
                "message": self.message,
                "game_id": self.game_id,
                "last_game_id": self.last_game_id,
                "last_reset": self.last_reset and phase == "ready",
                "resetting": self.resetting and phase == "recording",
                "issue": self.issue,
                "draft": self.draft["observations"] if self.draft else 0,
                "draft_key": self.draft_key(),
                "cells": self.physical,
                "confirmed_layout": self.confirmed_layout,
                "expected": cells_for(self.board) if self.armed else START,
                "rotated": self.rotated,
                "firmware": self.firmware,
                "clock": self.clock,
                "bad_frames": self.bad_frames,
                "version": self.version,
                # A position may stay unchanged for several polls. The optional
                # square check must distinguish new full reports from field updates.
                "sweep": {
                    "connection": self.link_epoch,
                    "number": self.reading_number,
                    "raw": self.raw if self.confirmed_layout else None,
                }
                if phase == "setup" and not self.armed
                else None,
                "dump_age": None
                if self.last_dump is None
                else round(time.monotonic() - self.last_dump, 1),
                "error": self.source_error,
            }
