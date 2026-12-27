"""Synthetic DGT responses. No serial port, local database or device access."""

import random
import unittest

from dgtledger.protocol import Decoder, Frame, dump_to_cells, update_cells

START = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"
DUMP = bytes.fromhex(
    "86 00 43 "
    "08 09 0a 0c 0b 0a 09 08 "
    "07 07 07 07 07 07 07 07 " + "00 " * 32 + "01 01 01 01 01 01 01 01 "
    "02 03 04 06 05 04 03 02"
)
LIFT = bytes.fromhex("8e 00 05 34 00")
PLACE = bytes.fromhex("8e 00 05 24 01")
VERSION = bytes.fromhex("93 00 05 01 02")
CLOCK = bytes.fromhex("8d 00 0a 00 05 28 00 04 59 09")
SERIAL = b"\x91\x00\x0812345"
SAMPLE = VERSION + SERIAL + DUMP + CLOCK + LIFT + PLACE


class TestFraming(unittest.TestCase):
    def test_every_split_and_concatenation(self):
        expected = [
            Frame(VERSION, "version", b"\x01\x02"),
            Frame(SERIAL, "unknown", b"12345"),
            Frame(DUMP, "dump", DUMP[3:]),
            Frame(CLOCK, "clock", CLOCK[3:]),
            Frame(LIFT, "field", b"\x34\x00"),
            Frame(PLACE, "field", b"\x24\x01"),
        ]
        for i in range(len(SAMPLE) + 1):
            decoder = Decoder()
            actual = decoder.feed(SAMPLE[:i]) + decoder.feed(b"") + decoder.feed(SAMPLE[i:])
            self.assertEqual(actual, expected, f"cut at {i}")
            self.assertEqual(decoder.finish(), [])
        decoder = Decoder()
        self.assertEqual([f for value in SAMPLE for f in decoder.feed(bytes([value]))], expected)

    def test_unknown_lengths_use_both_seven_bit_halves(self):
        for size in (3, 127, 128, 129, 255, 256, 512):
            body = b"\x7f" * (size - 3)
            raw = bytes([0x92, size >> 7, size & 127]) + body
            self.assertEqual(Decoder().feed(raw), [Frame(raw, "unknown", body)])

    def test_damaged_stream_resumes_at_very_next_header(self):
        for bad in (
            b"\x00\x00",
            b"\x86",
            b"\x86\x00",
            DUMP[:-1],
            b"\x92\x00\x00",
            b"\x92\x00\x01",
            b"\x92\x00\x02",
            b"\x92\x04\x01",
            b"\x92\x7f\x7f",
            b"\x86\x00\x05\x00\x00",
            b"\x8e\x00\x03",
            b"\x8d\x00\x0b",
            b"\x93\x00\x04",
            b"\x00" * 100_000,
        ):
            decoder = Decoder()
            *damage, good = decoder.feed(bad + PLACE)
            self.assertEqual(good, Frame(PLACE, "field", b"\x24\x01"))
            self.assertEqual(b"".join(f.raw for f in damage), bad)
            for frame in damage:
                self.assertEqual(frame.kind, "invalid")
                self.assertTrue(frame.error)
                self.assertLessEqual(len(frame.raw), 512)
            self.assertEqual(decoder.finish(), [])

    def test_bad_size_rejected_at_header_without_waiting_for_body(self):
        for header in ("93 00 06", "8e 00 04", "86 01 43", "8d 00 00", "8f 7f 7f"):
            frames = Decoder().feed(bytes.fromhex(header))
            self.assertEqual([f.kind for f in frames], ["invalid"])

    def test_disconnect_does_not_stitch_two_partial_messages(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(LIFT[:-1]), [])
        (partial,) = decoder.finish()
        self.assertEqual(partial.kind, "invalid")
        self.assertEqual(partial.raw, LIFT[:-1])
        self.assertEqual(decoder.finish(), [])
        self.assertEqual([f.kind for f in decoder.feed(LIFT[-1:] + DUMP)], ["invalid", "dump"])

    def test_seeded_noise_random_boundaries_and_lossless_tail(self):
        rng = random.Random(4821)
        chunks = [rng.randbytes(rng.randrange(1, 150)) + SAMPLE for _ in range(150)]
        stream = b"".join(chunks) + CLOCK[:6]
        decoder = Decoder()
        frames = []
        offset = 0
        while offset < len(stream):
            size = rng.randrange(1, 96)
            frames.extend(decoder.feed(stream[offset : offset + size]))
            offset += size
        frames.extend(decoder.finish())
        self.assertEqual(b"".join(f.raw for f in frames), stream)
        self.assertEqual(sum(f.raw == DUMP for f in frames), len(chunks))
        self.assertTrue(all((f.error is not None) == (f.kind == "invalid") for f in frames))
        self.assertEqual(frames[-1].raw, CLOCK[:6])


class TestBoardData(unittest.TestCase):
    def test_full_dump_and_move_in_either_sensor_order(self):
        self.assertEqual(dump_to_cells(DUMP[3:]), START)
        expected = "rnbqkbnrpppppppp" + "." * 20 + "P" + "." * 11 + "PPPP.PPPRNBQKBNR"
        for order in (LIFT + PLACE, PLACE + LIFT, PLACE + PLACE + LIFT + LIFT):
            dump, *events = Decoder().feed(DUMP + order)
            cells = dump_to_cells(dump.payload)
            for frame in events:
                cells = update_cells(cells, frame.payload)
            self.assertEqual(cells, expected)

    def test_fields_reconstruct_a_dump_with_every_piece_and_square(self):
        cells = "." * 64
        for index, code in enumerate(DUMP[3:]):
            cells = update_cells(cells, bytes((index, code)))
        self.assertEqual(cells, START)

    def test_first_and_last_squares_are_not_transposed(self):
        cells = update_cells(START, b"\x00\x06")
        self.assertEqual(cells, "Q" + START[1:])
        self.assertEqual(update_cells(cells, b"\x3f\x0c"), "Q" + START[1:63] + "q")

    def test_reject_result_markers_and_unknown_sensor_codes(self):
        for code in range(0x0D, 0x80):
            with self.assertRaises(ValueError):
                dump_to_cells(bytes([code]) + bytes(63))
            with self.assertRaises(ValueError):
                update_cells(START, bytes([32, code]))

    def test_require_well_formed_payloads_and_snapshot(self):
        for length in (0, 63, 65):
            with self.assertRaises(ValueError):
                dump_to_cells(bytes(length))
        for payload in (b"", b"\x12", b"\x40\x01", b"\x7f\x00", b"\x00\x00\x01"):
            with self.assertRaises(ValueError):
                update_cells(START, payload)
        for cells in ("", START[:-1], START + ".", "?" * 64):
            with self.assertRaises(ValueError):
                update_cells(cells, LIFT[3:])
