"""One temporary, read-only display of a paired phone's confirmed chess score."""

import re
import threading
import time

import chess

from .notation import MAX_PLIES
from .reconcile import cells_for
from .recorder import RESULTS

STALE_SECONDS = 15
EXPIRE_SECONDS = 60
MAX_BYTES = 24 * 1024
_WAITING = ("syncing", "setup")
_PLAYING = ("recording", "attention", "result", "checking", "syncing")
_PHASES = (*_WAITING, "checking", "ready", "recording", "attention", "result", "saved", "stopped")


class Occupied(ValueError):
    """The PC has a different board or has already received a later update."""


def _validate(data):
    if not isinstance(data, dict) or data.keys() != {"stream", "seq", "phase", "moves", "result"}:
        raise ValueError("Expected one live score.")
    stream, seq = data["stream"], data["seq"]
    phase, moves, result = data["phase"], data["moves"], data["result"]
    if (
        not isinstance(stream, str)
        or not re.fullmatch("[0-9a-f]{32}", stream)
        or type(seq) is not int
        or not 0 < seq < 2**63
        or phase not in _PHASES
        or result not in RESULTS
        or (phase != "saved" and result != "*")
        or not isinstance(moves, list)
        or len(moves) > MAX_PLIES
        or (moves and phase in (*_WAITING, "checking", "ready", "stopped"))
        or (not moves and phase in ("saved", "recording"))
        or any(not isinstance(m, str) or len(m) not in (4, 5) for m in moves)
    ):
        raise ValueError("Invalid live score.")


def _replay(moves):
    board = chess.Board()
    san = []
    for text in moves:
        move = board.parse_uci(text)
        if not move or move.uci() != text or board.is_game_over():
            raise ValueError("Invalid live move.")
        san.append(board.san_and_push(move))
    return cells_for(board), san


class LiveBoard:
    """A fresh score replaces the whole line, including after a correction or outage.

    The shared journal lock makes publishing a position and cancelling engine
    work atomic with the existing review admission checks.
    """

    def __init__(self, runtime):
        self.runtime = runtime
        self.clock = time.monotonic
        self._writes = threading.Lock()
        self._generation = 0
        self._sequences = {}
        self._stream = None
        self._last = 0.0
        self._score = None

    def clear(self):
        with self.runtime.store.lock:
            self._generation += 1
            self._stream = None
            self._score = None
            self._sequences.clear()

    def _current(self):
        if self._score and self.clock() - self._last >= EXPIRE_SECONDS:
            self._score = None
        return self._score

    def snapshot(self):
        with self.runtime.store.lock:
            score = self._current()
            if not score or self.runtime.device:
                return None
            return {**score, "stale": self.clock() - self._last >= STALE_SECONDS}

    @property
    def blocked(self):
        with self.runtime.store.lock:
            score = self._current()
            return bool(score and score["phase"] in _PLAYING)

    def _admit(self, stream, seq, generation):
        r = self.runtime
        if generation != self._generation or r.stopping.is_set() or r.device or r.local_blocked:
            raise Occupied()
        if seq <= self._sequences.get(stream, 0):
            raise Occupied()
        if stream != self._stream and self._current() and self.clock() - self._last < STALE_SECONDS:
            raise Occupied()

    def update(self, data):
        _validate(data)
        stream, seq = data["stream"], data["seq"]
        phase, moves = data["phase"], data["moves"]
        with self.runtime.store.lock:
            generation = self._generation
        with self._writes:
            with self.runtime.store.lock:
                self._admit(stream, seq, generation)
                prior = self._current()
            # Heartbeats reuse the last replay. Check longer or corrected lines
            # without holding up desktop reads, recording or archive imports.
            cells, san = None, []
            if phase not in (*_WAITING, "stopped"):
                if prior and prior["cells"] and prior["moves"] == moves:
                    cells, san = prior["cells"], prior["san"]
                else:
                    cells, san = _replay(moves)
            with self.runtime.store.lock:
                # A receiver stop or local USB connection can clear the view
                # while replay runs. Never republish across that boundary.
                self._admit(stream, seq, generation)
                # Keep a small ordering window even after a stop. A late request
                # must never bring the old position back or clear a newer board.
                self._sequences.pop(stream, None)
                self._sequences[stream] = seq
                if len(self._sequences) > 8:
                    del self._sequences[next(iter(self._sequences))]
                if phase == "stopped":
                    if self._stream == stream:
                        self._score = None
                else:
                    self._stream = stream
                    self._last = self.clock()
                    self._score = {
                        "phase": phase,
                        "moves": moves.copy(),
                        "san": san,
                        "cells": cells,
                        "result": data["result"],
                    }
                    if phase in _PLAYING:
                        self.runtime.cancel.set()
                return seq
