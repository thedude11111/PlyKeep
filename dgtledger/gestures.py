"""Recognise the two-king DGT result signal, never adjudicate a game.

Explicit pairs in FIDE's technical meeting (p. 9) and DGT LiveChess (p. 34)
take precedence over less specific advice about opposite-coloured squares.
https://worldrapidandblitz2024.fide.com/wp-content/uploads/2024/12/Technical-Meeting.pdf#page=9
https://www.metrowestchess.org/community/Knowledge/DGT_Boards/Manual-LiveChess-v1.4.5.pdf#page=34
Lift both before placing either, then wait five seconds.
https://metrowestchess.org/community/knowledge/dgt_boards/52-e-board-end-of-game-king-placement.pdf
"""

from math import isfinite

_D5, _E5, _D4, _E4 = 27, 28, 35, 36  # Row-major a8 through h1.
_CENTER = {_D5, _E5, _D4, _E4}
_SYMBOLS = frozenset(".PRNBKQprnbkq")
_RESULTS = {
    frozenset((_D5, _E4)): "1-0",
    frozenset((_D4, _E5)): "0-1",
    frozenset((_D4, _D5)): "1/2-1/2",
    frozenset((_E4, _E5)): "1/2-1/2",
}
_HOLD_SECONDS = 5.0
# Local safeguards against stale lifts during setup, not DGT protocol timings.
_LIFT_WINDOW = 3.0
_PLACE_WINDOW = 10.0


def _valid(cells: str) -> bool:
    return isinstance(cells, str) and len(cells) == 64 and set(cells) <= _SYMBOLS


def result_gesture(cells: str) -> str | None:
    """Identify a pattern only. It could be a stale dump or a position being set up."""
    if not _valid(cells) or cells.count("K") != 1 or cells.count("k") != 1:
        return None
    return _RESULTS.get(frozenset((cells.index("K"), cells.index("k"))))


def _separated(cells: str) -> bool:
    if cells.count("K") != 1 or cells.count("k") != 1:
        return False
    row, col = divmod(cells.index("K"), 8)
    other_row, other_col = divmod(cells.index("k"), 8)
    return max(abs(row - other_row), abs(col - other_col)) > 1


def _compatible(origin: str, cells: str, final: bool) -> bool:
    """Only the kings and any pieces displaced by their new squares may change."""
    for i, (before, after) in enumerate(zip(origin, cells)):
        if before == after or (before in "Kk" and after == "."):
            continue
        if i in _CENTER and (after in "Kk" or (after == "." and not final)):
            continue
        return False
    return True


class GestureTracker:
    """Feed every field update, full dump and timer tick during one active game.

    Pass monotonic seconds. While pending, suspend move inference and tick
    periodically with the latest cells. Reset on a stream gap or a game change.
    A result is returned once. Sensor loss or uncertain gestures require manual
    entry. Both board orientations use the same pairs of square colours.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._origin: str | None = None
        self._first_lift: float | None = None
        self._both_lifted: float | None = None
        self._signal: str | None = None
        self._since = 0.0
        self._last_time: float | None = None

    @property
    def pending(self) -> bool:
        """Both kings have been lifted and a signal is still possible."""
        return self._both_lifted is not None

    def hold_complete(self, at: float) -> bool:
        """Was the entire signal already held for five seconds at this reading?"""
        return self._signal is not None and at - self._since >= _HOLD_SECONDS

    def observe(self, cells: str, now: float) -> str | None:
        """Return a PGN result after the complete signal has held for five seconds."""
        if (
            not _valid(cells)
            or not isfinite(now)
            or (self._last_time is not None and now < self._last_time)
        ):
            self.reset()
            return None
        self._last_time = now

        # A normal full position immediately releases a cancelled gesture.
        if _separated(cells):
            self.reset()
            self._last_time = now
            self._origin = cells
            return None
        if self._origin is None:
            return None

        if self._signal is not None:
            if cells != self._signal:
                self.reset()
            elif self.hold_complete(now):
                self.reset()
                return result_gesture(cells)
            return None

        white, black = cells.count("K"), cells.count("k")
        if max(white, black) > 1 or not _compatible(self._origin, cells, bool(white and black)):
            self.reset()
            return None

        if self._both_lifted is None:
            if self._first_lift is None:
                self._first_lift = now
            if now - self._first_lift > _LIFT_WINDOW or (white and black):
                self.reset()
            elif not white and not black:
                self._both_lifted = now
            else:
                king = "K" if white else "k"
                if self._origin[cells.index(king)] != king:
                    self.reset()
            return None

        if now - self._both_lifted > _PLACE_WINDOW:
            self.reset()
        elif white and black:
            if result_gesture(cells) is None:
                self.reset()
            else:
                self._signal, self._since = cells, now
        elif (white or black) and cells.index("K" if white else "k") not in _CENTER:
            self.reset()
        return None
