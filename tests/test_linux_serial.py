"""Linux PTY integration. Run with python -m unittest discover -s tests -p test_linux_serial.py.

Uses only disposable /dev/pts terminals and a temporary SQLite file. The real
pySerial reader handles both connections. Only port enumeration is substituted.
This tests the OS serial boundary, not USB enumeration, timing or the DGT hardware.
"""

import os
import select
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from serial.tools.list_ports_common import ListPortInfo

from dgtledger import transport
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.recorder import Recorder
from dgtledger.store import Store

# Sensor order a8..h1, independent of the application decoder.
START = (
    bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
    + b"\x07" * 8
    + bytes(32)
    + b"\x01" * 8
    + bytes.fromhex("02 03 04 06 05 04 03 02")
)
DUMP = b"\x86\x00\x43"
FIELD = b"\x8e\x00\x05"


@contextmanager
def terminal(port):
    try:
        master, slave = os.openpty()
    except OSError as exc:
        raise unittest.SkipTest(f"Cannot create a pseudo-terminal: {exc}") from exc
    try:
        port.symlink_to(os.ttyname(slave))
        yield master
    finally:
        os.close(master)
        os.close(slave)
        port.unlink(missing_ok=True)


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "openpty"), "Linux PTY required")
class SerialIntegration(unittest.TestCase):
    def test_capture_across_unplug(self):
        with ExitStack() as resources:
            root = Path(resources.enter_context(tempfile.TemporaryDirectory()))
            port = root / "synthetic-usb"
            info = ListPortInfo(str(port), skip_link_detection=True)
            info.vid, info.pid = 0x045B, 0x8111
            info.serial_number = "simulated"
            resources.enter_context(patch.object(transport.list_ports, "comports", lambda: [info]))
            store = Store(root / "session.sqlite3")
            resources.callback(store.close)
            rec = Recorder(store)
            stop = threading.Event()
            pool = resources.enter_context(ThreadPoolExecutor(max_workers=1))
            resources.callback(stop.set)
            writes, received = [], bytearray()
            pieces = bytearray(START)

            def until(condition):
                deadline = time.monotonic() + 5
                while not condition():
                    if worker.done():
                        worker.result()
                        self.fail("Serial worker stopped unexpectedly")
                    if time.monotonic() >= deadline:
                        self.fail(f"Timed out waiting for recorder. State {rec.state()}")
                    rec.tick()
                    time.sleep(0.01)

            def expect(command):
                self.assertTrue(select.select([master], [], [], 5)[0], f"No {command!r} command")
                self.assertEqual(os.read(master, 1), command)

            def send(data):
                self.assertEqual(os.write(master, data), len(data))
                received.extend(data)

            def journal_caught_up():
                with store.lock:
                    size = store.db.execute("SELECT sum(length(raw)) FROM chunks").fetchone()[0]
                return size == len(received)

            def handshake():
                expect(b"\x4d")
                send(b"\x93\x00\x05\x04\x02")
                expect(b"\x44")
                # A stale complete position and lift must not survive startup.
                send(DUMP + START + FIELD + b"\x34\x00")
                self.assertEqual(rec.state()["phase"], "syncing")
                expect(b"\x42")
                # Force an actual read boundary in the middle of a frame.
                send(DUMP + pieces[:9])
                until(journal_caught_up)
                self.assertIsNone(rec.state()["cells"])
                send(pieces[9:])
                until(lambda: rec.state()["cells"] is not None)
                self.assertIsNotNone(rec.state()["firmware"])

            def move(start, end):
                pieces[end], pieces[start] = pieces[start], 0
                send(FIELD + bytes([start, 0]) + FIELD + bytes([end, pieces[end]]))
                # Let the recorder request a dump after field changes settle.
                until(lambda: select.select([master], [], [], 0)[0])
                expect(b"\x42")
                send(DUMP + pieces)

            def sent(command):
                writes.append(command)
                rec.sent(command)

            with terminal(port) as master:
                worker = pool.submit(
                    transport.run_serial,
                    str(port),
                    rec.feed,
                    rec.status,
                    stop,
                    dump_request=rec.dump_request,
                    on_write=sent,
                )
                handshake()
                self.assertEqual(rec.state()["phase"], "ready")
                move(53, 45)  # f3
                until(lambda: store.active() is not None)
                game_id = store.active()["id"]
                move(12, 28)  # ...e5
                until(lambda: store.get(game_id)["moves"] == ["f2f3", "e7e5"])
                # Disconnect halfway through a field update.
                send(FIELD[:2])
                until(journal_caught_up)

            until(lambda: rec.state()["link"] == "disconnected")
            with terminal(port) as master:
                handshake()
                self.assertEqual(rec.state()["game_id"], game_id)
                move(54, 38)  # g4
                until(lambda: len(store.get(game_id)["moves"]) == 3)
                move(3, 39)  # ...Qh4#
                until(lambda: rec.state()["last_game_id"] == game_id)
                stop.set()
                worker.result(timeout=5)

            # Exact stream, including startup, fragments and fresh dumps.
            self.assertEqual(b"".join(writes), bytes.fromhex("4d 44 42 42 42") * 2)
            stored = store.db.execute("SELECT raw FROM chunks ORDER BY id")
            self.assertEqual(b"".join(row["raw"] for row in stored), received)
            events = list(reversed(store.events()))
            self.assertIn("invalid", [event["kind"] for event in events])
            self.assertIn("gap", [event["kind"] for event in events])
            self.assertEqual([e["kind"] for e in events].count("move"), 4)
            self.assertEqual(store.counts()["games"], 1)
            game = store.get(game_id)
            self.assertFalse(game["live"])
            self.assertTrue(game["flags"])
            self.assertEqual(game["result"], "0-1")
            exported = parse_pgn(export_pgn(game))[0]
            self.assertEqual(exported["moves"], ["f2f3", "e7e5", "g2g4", "d8h4"])
