"""Synthetic 0x8d payloads. No board or clock is accessed."""

import unittest

from dgtledger.clock import read_clock


class ClockTests(unittest.TestCase):
    def test_physical_sides_and_bcd(self):
        sample = read_clock(bytes.fromhex("21 23 45 02 34 56 0d"))
        self.assertEqual(
            sample,
            {
                "left": 2 * 3600 + 34 * 60 + 56,
                "right": 3600 + 23 * 60 + 45,
                "running": True,
                "status": 0x0D,
                "lever": False,
                "active": "left",
            },
        )

    def test_stopped_with_flag_at_zero(self):
        sample = read_clock(bytes.fromhex("30 00 00 69 59 59 12"))
        self.assertEqual(sample["right"], 0)
        self.assertEqual(sample["left"], 35999)
        self.assertEqual(sample["active"], "right")
        self.assertIs(sample["lever"], True)
        self.assertIs(sample["running"], False)

    def test_lever_not_used_to_infer_turn(self):
        for status, active in [(0, None), (3, None), (0x1B, None), (0x0B, "left"), (0x11, "right")]:
            with self.subTest(status=status):
                sample = read_clock(bytes([0, 1, 0, 0, 1, 0, status]))
                self.assertEqual(sample["active"], active)
                self.assertEqual(sample["lever"], bool(status & 2))

    def test_empty_malformed_or_disconnected(self):
        for raw in (b"", bytes(7), bytes(6), bytes(8), bytes.fromhex("20 01 00 20 01 00 29")):
            self.assertIsNone(read_clock(raw))
        valid = bytes.fromhex("20 05 00 20 05 00 13")
        for i in range(7):
            invalid = bytearray(valid)
            invalid[i] |= 0x80
            self.assertIsNone(read_clock(bytes(invalid)))
        self.assertIsNone(read_clock(valid[:-1] + b"\x40"))

    def test_ack_on_either_side(self):
        for raw in (
            "00 0a 10 00 01 00 00",
            "00 10 00 00 0a 00 00",
            "0a 10 01 00 00 00 00",
            "00 00 00 0a 10 01 00",
        ):
            self.assertIsNone(read_clock(bytes.fromhex(raw)))

    def test_bcd_validation_on_both_displays(self):
        for offset in (0, 3):
            for pos, value in [(0, 0x2A), (1, 0x60), (1, 0x3D), (2, 0x60), (2, 0x1F)]:
                with self.subTest(offset=offset, pos=pos, value=value):
                    buf = bytearray.fromhex("20 05 00 20 05 00 09")
                    buf[offset + pos] = value
                    self.assertIsNone(read_clock(bytes(buf)))
