"""Offline DGT signal checks using physical layouts rather than chess moves."""

import itertools
import unittest

from dgtledger.gestures import GestureTracker, result_gesture


def layout(**pieces):
    cells = ["."] * 64
    for square, symbol in pieces.items():
        file, rank = square
        cells[8 * (8 - int(rank)) + "abcdefgh".index(file)] = symbol
    return "".join(cells)


INITIAL = layout(e1="K", e8="k", a2="P")
LIFTED = layout(a2="P")
WHITE = layout(e4="K", d5="k", a2="P")
BLACK = layout(d4="K", e5="k", a2="P")
DRAW = layout(e4="K", e5="k", a2="P")


class TestPatterns(unittest.TestCase):
    def test_every_ordered_pair_of_king_squares(self):
        pairs = {
            ("d5", "e4"): "1-0",
            ("d4", "e5"): "0-1",
            ("d4", "d5"): "1/2-1/2",
            ("e4", "e5"): "1/2-1/2",
        }
        squares = [file + rank for file in "abcdefgh" for rank in "12345678"]
        for first, second in itertools.permutations(squares, 2):
            expected = pairs.get((first, second), pairs.get((second, first)))
            self.assertEqual(result_gesture(layout(**{first: "K", second: "k"})), expected)

    def test_duplicates_bad_symbols_and_short_frames(self):
        for cells in (WHITE[:-1], WHITE + ".", "K" + WHITE[1:], "?" + WHITE[1:], LIFTED):
            self.assertIsNone(result_gesture(cells))


class TestGestureTracker(unittest.TestCase):
    def setUp(self):
        self.tracker = GestureTracker()
        self.observe = self.tracker.observe

    def arm(self):
        self.tracker.reset()
        self.assertIsNone(self.observe(INITIAL, 0))
        self.assertIsNone(self.observe(LIFTED, 1))
        self.assertTrue(self.tracker.pending)

    def test_both_orders_held_for_five_seconds_once(self):
        for signal, result in ((WHITE, "1-0"), (BLACK, "0-1"), (DRAW, "1/2-1/2")):
            for reverse, first_king in itertools.product((False, True), "Kk"):
                with self.subTest(result=result, reverse=reverse, first=first_king):
                    self.tracker.reset()
                    other = first_king.swapcase()
                    for index, cells in enumerate(
                        (
                            INITIAL,
                            INITIAL.replace(first_king, "."),
                            LIFTED,
                            signal.replace(other, "."),
                            signal,
                        )
                    ):
                        self.assertIsNone(self.observe(cells[::-1] if reverse else cells, index))
                        self.assertEqual(self.tracker.pending, index >= 2)
                    observed = signal[::-1] if reverse else signal
                    self.assertIsNone(self.observe(observed, 8.999))
                    self.assertEqual(self.observe(observed, 9), result)
                    self.assertFalse(self.tracker.pending)
                    self.assertIsNone(self.observe(observed, 30))

    def test_batched_updates_share_timestamp(self):
        for cells in (INITIAL, LIFTED, WHITE):
            self.assertIsNone(self.observe(cells, 0))
        self.assertEqual(self.observe(WHITE, 5), "1-0")

    def test_lift_must_be_observed_after_a_normal_position(self):
        for sequence in (
            [WHITE],
            [LIFTED, WHITE],
            [INITIAL, WHITE],
            [INITIAL, INITIAL.replace("K", "."), WHITE],
            [BLACK, LIFTED, WHITE],
        ):
            self.tracker.reset()
            for index, cells in enumerate(sequence):
                self.assertIsNone(self.observe(cells, index))
                self.assertFalse(self.tracker.pending)
            self.assertIsNone(self.observe(WHITE, 8))

    def test_legal_king_walk_into_centre_and_cancelled_lift(self):
        for cells in (
            layout(e3="K", e8="k"),
            layout(e8="k"),
            layout(e4="K", e8="k"),
            layout(e4="K"),
            layout(e4="K", e7="k"),
        ):
            self.assertIsNone(self.observe(cells, 1))
            self.assertFalse(self.tracker.pending)
        self.assertIsNone(self.observe("." * 64, 2))
        self.assertTrue(self.tracker.pending)
        self.assertIsNone(self.observe(layout(e4="K", e7="k"), 3))
        self.assertFalse(self.tracker.pending)

    def test_change_during_hold_cancels_instead_of_switching_result(self):
        for interruption in (
            BLACK,
            LIFTED,
            WHITE.replace("P", "."),
            WHITE[:60],
            "k" + WHITE[1:],
            layout(d4="K", a2="P"),
        ):
            self.arm()
            self.assertIsNone(self.observe(WHITE, 2))
            self.assertIsNone(self.observe(interruption, 6.9))
            self.assertFalse(self.tracker.pending)
            self.assertIsNone(self.observe(WHITE, 7))
            self.assertIsNone(self.observe(WHITE, 15))

    def test_no_stale_pending_after_timeouts(self):
        self.assertIsNone(self.observe(INITIAL, 0))
        self.assertIsNone(self.observe(INITIAL.replace("k", "."), 1))
        self.assertIsNone(self.observe(LIFTED, 4.1))
        self.assertFalse(self.tracker.pending)
        self.arm()
        for i in range(2, 13):
            self.assertIsNone(self.observe(LIFTED, i))
        self.assertFalse(self.tracker.pending)
        self.assertIsNone(self.observe(WHITE, 13))
        self.assertIsNone(self.observe(WHITE, 18))

    def test_nonstandard_and_setup_placements(self):
        for cells in (
            layout(c4="K", a2="P"),
            layout(e4="K", d4="k", a2="P"),
            layout(e5="K", d5="k", a2="P"),
            layout(e5="k", d4="K", b2="P"),
            layout(e4="K", d5="k", a2="P", d6="K"),
            "." * 64,
        ):
            self.arm()
            self.assertIsNone(self.observe(cells, 2))
            self.assertFalse(self.tracker.pending)
            self.assertIsNone(self.observe(cells, 8))

    def test_allow_only_the_two_destinations_to_be_cleared(self):
        for square, result in (("d5", "1-0"), ("d4", None)):
            self.tracker.reset()
            self.observe(layout(e1="K", e8="k", a2="P", **{square: "N"}), 0)
            self.observe(layout(a2="P", **{square: "N"}), 1)
            self.observe(LIFTED, 2)
            self.observe(WHITE, 3)
            self.assertEqual(self.observe(WHITE, 8), result)

    def test_reset_and_time_discontinuity(self):
        for instant in (1, float("nan"), float("inf"), None):
            self.arm()
            self.observe(WHITE, 2)
            if instant is None:
                self.tracker.reset()
            else:
                self.assertIsNone(self.observe(WHITE, instant))
            self.assertFalse(self.tracker.pending)
            self.assertIsNone(self.observe(WHITE, 12))

    def test_fresh_lifts_required_after_a_timeout_and_rearm(self):
        self.arm()
        self.assertIsNone(self.observe(WHITE, 12))
        self.assertFalse(self.tracker.pending)
        self.assertIsNone(self.observe(WHITE, 19))
        self.assertIsNone(self.observe(INITIAL, 20))
        self.assertIsNone(self.observe(LIFTED, 22))
        self.assertIsNone(self.observe(DRAW, 23))
        self.assertEqual(self.observe(DRAW, 28), "1/2-1/2")
        self.assertFalse(self.tracker.pending)

    def test_cannot_substitute_one_missing_king_for_another(self):
        self.observe(INITIAL, 0)
        self.observe(layout(e1="K", a2="P"), 1)
        self.observe(layout(e5="k", a2="P"), 2)
        self.observe(LIFTED, 3)
        self.assertFalse(self.tracker.pending)
        self.observe(BLACK, 4)
        self.assertIsNone(self.observe(BLACK, 9))

    def test_central_king_can_return_to_its_square_after_both_lift(self):
        # e4 itself is already occupied by the white king in this endgame.
        self.observe(layout(e4="K", e7="k", a2="P"), 1)
        self.observe(layout(e4="K", a2="P"), 2)
        self.observe(LIFTED, 3)
        self.observe(layout(e4="K", a2="P"), 4)
        self.assertTrue(self.tracker.pending)
        self.assertIsNone(self.observe(WHITE, 5))
        self.assertEqual(self.observe(WHITE, 10), "1-0")

    def test_reset_full_position_during_hold_does_not_end_game(self):
        self.arm()
        self.observe(WHITE, 2)
        self.assertTrue(self.tracker.pending)
        self.assertIsNone(self.observe(INITIAL, 8))
        self.assertFalse(self.tracker.pending)
        self.assertIsNone(self.observe(WHITE, 14))
