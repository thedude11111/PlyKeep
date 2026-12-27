"""Exercise Android capture -> pinned Wi-Fi -> a disposable Windows ledger and back up.

Use with a dedicated, disposable Android Studio emulator running the debug and androidTest
APKs. No external listener, existing desktop library, user pairing, or physical phone.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import chess
import chess.pgn

from dgtledger import collection, phone
from dgtledger.analysis import analyse
from dgtledger.live import STALE_SECONDS
from dgtledger.notation import export_pgn
from dgtledger.reconcile import cells_for
from dgtledger.runtime import Runtime
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source

RUNNER = "org.plykeep.mobile.bench.test/androidx.test.runner.AndroidJUnitRunner"
CLAZZ = "org.dgtledger.mobile.LedgerDeviceTest"
LINE = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"]


def check(condition, error):
    if not condition:
        raise ValueError(error)


def expected_bytes(*, refresh=False, idle=False, long_outage=False):
    board = chess.Board()

    def dump():
        return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board))

    raw = b"\x93\x00\x05\x04\x02" + dump() + dump()
    for move in LINE:
        board.push_uci(move)
        raw += dump()
        if refresh and move == LINE[0]:
            raw += dump()
        if idle and move == LINE[1]:
            raw += dump() * 3
        if long_outage and move == LINE[3]:
            raw += dump() * 6
    return raw


class _BenchInbox(phone._Inbox):
    """An active PC import holds this same lock in production."""

    def __init__(self, runtime, busy):
        super().__init__(phone.Identity.create(), runtime, threading.Lock())
        self.busy = busy
        self.busy_at = 0 if busy == "yes" else None
        self.attempts = []
        self.live_outage = threading.Event()
        self.rejected_count = 0
        self.receiver_returned = None
        self.recovery_seconds = None
        self.live_rejected = threading.Event()
        self.live_checks = []
        self.idle_attempts = []
        self.idle_done = threading.Event()

    async def _handle(self, request):
        # A temporary outage inside this disposable loopback fixture. Successful
        # requests still traverse the real TLS, authorization and validation path.
        if request.url.path == "/v1/live" and self.live_outage.is_set():
            self.rejected_count += 1
            self.live_rejected.set()
            return 503, {}
        return await super()._handle(request)

    async def _live(self, request):
        # Observe four consecutive authenticated requests starting at e5.
        # Score equality alone cannot show whether a heartbeat reached the PC.
        if self.idle_done.is_set():
            return await super()._live(request)
        payload = json.loads(await request.body())
        if not self.idle_attempts and payload["moves"] != LINE[:2]:
            return await super()._live(request)
        if len(self.idle_attempts) in (1, 2):
            reply = 503, {}
        else:
            reply = await super()._live(request)
        self.idle_attempts.append((time.monotonic(), reply[0], payload.pop("seq"), payload))
        if len(self.idle_attempts) == 4:
            self.idle_done.set()
        return reply

    def check_idle(self):
        check(self.idle_done.wait(3), "No automatic heartbeat recovery on an unchanged position")
        times, statuses, sequences, scores = zip(*self.idle_attempts, strict=True)
        check(statuses == (200, 503, 503, 200), "Unexpected heartbeat recovery sequence")
        check(len(set(sequences)) == 4 and sorted(sequences) == list(sequences), "Live ordering")
        check(all(score == scores[0] for score in scores), "Position changed during idle test")
        check(times[1] - times[0] >= 4, "Healthy heartbeat unexpectedly sent early")
        check(times[-1] - times[0] < STALE_SECONDS, "Idle recovery missed freshness window")

    def live_check(self, command, stopping):
        action = command["op"]
        if action == "arm-auto":
            # Pairing may already have sent games from a previous bench run.
            check(self.busy == "auto" and self.busy_at is None, "Unexpected retry setup")
            self.busy_at = len(self.attempts)
            return
        if action == "auto-receipt":
            check(self.busy == "auto" and self.busy_at is not None, "Retry was not armed")
            statuses = [code for code, _ in self.attempts[self.busy_at :]]
            check(statuses == [409, 200], f"Expected automatic archive retry, got {statuses}")
            self.live_checks.append(action)
            return
        if action == "outage":
            self.rejected_count = 0
            self.live_rejected.clear()
            self.live_outage.set()
            return
        if action == "resume-view":
            check(self.rejected_count >= 5, "Live sender did not enter prolonged backoff")
            old = self.runtime.phone_live.snapshot()
            check(old and old["stale"] and old["moves"] == LINE[:3], "Expected stale score")
            self.receiver_returned = time.monotonic()
            self.live_outage.clear()
            return
        if action == "rejected":
            deadline = time.monotonic() + 10
            while not self.live_rejected.wait(0.05):
                check(not stopping.is_set(), "Live fixture stopped")
                check(time.monotonic() < deadline, "No automatic live attempt during PC outage")
            current = self.runtime.status()["phone_live"]
            check(current is not None and current["moves"] == [], "Outage changed PC score")
            self.live_checks.append("outage")
            return
        if action == "recover":
            self.live_outage.clear()
        elif action == "idle":
            self.check_idle()
            self.live_checks.append("idle-recovered")
        else:
            check(action == "expect", "Unknown live fixture command")
        phase, plies = command["phase"], command["plies"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            check(not stopping.is_set(), "Live fixture stopped")
            current = self.runtime.status()["phone_live"]
            if phase == "stopped" and current is None:
                self.live_checks.append("stopped")
                return
            if current and current["phase"] == phase and current["moves"] == LINE[:plies]:
                break
            time.sleep(0.05)
        else:
            raise ValueError(f"PC did not receive live {phase} at {plies} plies")
        board, san = chess.Board(), []
        for uci in LINE[:plies]:
            move = chess.Move.from_uci(uci)
            san.append(board.san(move))
            board.push(move)
        check(current["san"] == san, "PC live SAN mismatch")
        check(current["cells"] == cells_for(board), "PC live board mismatch")
        check(current["result"] == ("1-0" if phase == "saved" else "*"), "PC live result")
        check(current["stale"] is False, "PC live reading was already stale")
        if plies == 5 and self.receiver_returned is not None:
            self.recovery_seconds = round(time.monotonic() - self.receiver_returned, 3)
            check(self.recovery_seconds < 8, "New move waited for the long idle retry")
        self.live_checks.append(f"{phase}:{plies}")

    def _receive(self, stream, size, digest):
        if len(self.attempts) == self.busy_at:
            with self.pull_lock:
                result = super()._receive(stream, size, digest)
        else:
            result = super()._receive(stream, size, digest)
        self.attempts.append((result[0], time.monotonic()))
        return result


def test_bridge(adb, inbox):
    """In-memory QR and credential-free assertions over the emulator's host loopback."""
    with socket.create_server(("127.0.0.1", 0)) as qr:
        qr.settimeout(1)
        port = qr.getsockname()[1]
        data = base64.b64decode(inbox.invite("10.0.2.2").split(",", 1)[1], validate=True)
        errors = []
        finished = threading.Event()
        stopping = threading.Event()

        def accept():
            deadline = time.monotonic() + 220
            while not stopping.is_set() and time.monotonic() < deadline:
                try:
                    return qr.accept()[0]
                except TimeoutError:
                    continue
            raise ValueError("Live fixture closed or timed out")

        def image():
            try:
                with accept() as conn:
                    conn.sendall(data)
                while not finished.is_set() and not stopping.is_set():
                    with accept() as conn:
                        conn.settimeout(30)
                        with conn.makefile("rwb") as channel:
                            raw = channel.readline(1025)
                            check(len(raw) <= 1024 and raw.endswith(b"\n"), "Live fixture framing")
                            command = json.loads(raw)
                            if command == {"op": "done"}:
                                finished.set()
                            else:
                                inbox.live_check(command, stopping)
                            channel.write(b'{"ok":true}\n')
                            channel.flush()
            except (OSError, ValueError, KeyError) as error:
                errors.append(error)

        worker = threading.Thread(target=image, daemon=True)
        worker.start()
        try:
            result = adb(
                "shell",
                "am",
                "instrument",
                "-w",
                "-e",
                "class",
                CLAZZ + "#pairAndSyncOverVirtualWifi",
                "-e",
                "qrport",
                str(port),
                "-e",
                "busy",
                inbox.busy,
                RUNNER,
            )
        finally:
            stopping.set()
            worker.join(2)
        if "OK (1 test)" not in result:
            if errors:
                raise ValueError("Desktop live fixture failed") from errors[0]
            raise ValueError("Emulator did not complete the transfer.\n" + result[-1400:])
        check(inbox.state()["paired"], "No QR confirmation")
        check(finished.is_set(), "Emulator did not finish live assertions")
        check("idle-recovered" in inbox.live_checks, "Emulator skipped idle recovery")
        if inbox.busy == "auto":
            check("auto-receipt" in inbox.live_checks, "Emulator skipped automatic archive retry")
            check(inbox.recovery_seconds is not None, "Emulator skipped prolonged live outage")
        check(not worker.is_alive(), "Live fixture did not stop")
        check(not errors, "Desktop live fixture failed")


def verify(store, root, engine, *, long_outage=False):
    ids = [g["id"] for g in store.listing()]
    check(bool(ids), "No imported games")
    game = store.get(ids[0])
    check(game["event"] == "Android bench", "Unexpected game")
    check(game["moves"] == LINE and game["result"] == "1-0", "Move or result mismatch")
    snapshot, ident = trace_source(store, game["id"])
    trace = sensor_trace(snapshot, ident)
    # Sensor replay emits the start and changed layouts. The duplicate e4 and e5
    # dumps refresh the hardware link only. Their exact bytes are checked below.
    check(
        trace["readings"] == len(LINE) + 1 and trace["gaps"] == 0,
        f"Unexpected physical trace ({trace['readings']} positions, {trace['gaps']} gaps)",
    )
    wire = expected_bytes()
    # Pairing uploads existing history. The new finish then sends just that game and a
    # bounded overlap of sensor rows. Compare every received byte using original IDs.
    archives = {trace_source(store, game_id)[0] for game_id in ids}
    chunks = {}
    rows = 0
    for archive in archives:
        with closing(sqlite3.connect(archive.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            check(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "Invalid SQLite copy")
            count = db.execute("SELECT count(*) FROM games").fetchone()[0]
            rows += count
            if archive == snapshot:
                check(count == 1, "The latest upload resent previously acknowledged games")
            for key, value in db.execute("SELECT id, raw FROM chunks ORDER BY id"):
                check(chunks.setdefault(key, value) == value, "Overlapping reads changed")
    check(rows == len(ids), "A game was duplicated across uploads")
    check(sorted(chunks) == list(range(1, len(chunks) + 1)), "Missing USB chunks")
    raw = b"".join(chunks[key] for key in sorted(chunks))
    version = b"\x93\x00\x05\x04\x02"
    sessions = raw.split(version)
    check(sessions[0] == b"" and len(sessions) == len(ids) + 1, "Unexpected USB sessions")
    # Earlier runs may use any bench transcript. The newest game must match
    # the chosen run, including the duplicate readings that kept USB fresh.
    current = expected_bytes(refresh=True, idle=True)
    extended = expected_bytes(refresh=True, idle=True, long_outage=True)
    valid = {wire, expected_bytes(refresh=True), current, extended}
    if long_outage:
        current = extended
    check(all(version + session in valid for session in sessions[1:]), "USB byte mismatch")
    check(version + sessions[-1] == current, "Missing fresh retry readings")
    summary = {
        "games_on_pc": len(ids),
        "archives_verified": len(archives),
        "games_in_last_upload": 1,
        "plies": len(LINE),
        "result": game["result"],
        "last_game_session_bytes": len(current),
        "archive_rx_bytes": len(raw),
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "readings": trace["readings"],
        "trace_steps": len(trace["steps"]),
    }
    if engine:
        report = analyse(str(engine.resolve()), game["start_fen"], game["moves"])
        check(len(report["positions"]) == 8, "Engine did not cover the score")
        with store.transaction():
            store.put_analysis(game["id"], report)
        summary["engine"] = report["engine"]
        summary["positions_analysed"] = len(report["positions"])
        score = chess.pgn.read_game(io.StringIO(export_pgn(game, report)))
        check(
            not score.errors and [m.uci() for m in score.mainline_moves()] == LINE, "PGN mismatch"
        )

    saved = root / "full.zip"
    destination = root / "recovered"
    receipt = collection.bundle(store, saved)
    collection.recover(saved, destination, sha256=receipt["sha256"])
    with closing(Store(destination / "ledger.sqlite3")) as restored:
        check(
            sensor_trace(*trace_source(restored, game["id"])) == trace, "Recovered trace mismatch"
        )
        if engine:
            check(restored.analysis(game["id"]) == report, "Recovered review mismatch")
    summary["recovered"] = True
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="Dedicated emulator, e.g. emulator-5582")
    parser.add_argument("--engine", type=Path)
    busy = parser.add_mutually_exclusive_group()
    busy.add_argument(
        "--busy-once",
        dest="busy",
        action="store_const",
        const="yes",
        help="Exercise Sync now after HTTP 409",
    )
    busy.add_argument(
        "--busy-auto",
        dest="busy",
        action="store_const",
        const="auto",
        help="Exercise a prolonged live outage and hands-off archive retry during capture",
    )
    parser.set_defaults(busy="no")
    args = parser.parse_args()
    if args.engine:
        check(args.engine.is_file(), "Choose an installed Stockfish executable.")
    check(re.fullmatch(r"emulator-[0-9]+", args.serial), "Test APK requires a disposable emulator")
    sdk = Path(os.environ["ANDROID_HOME"])
    exe = sdk / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")

    def adb(*options):
        result = subprocess.run(
            [str(exe), "-s", args.serial, *options],
            timeout=240,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        return result.stdout.strip()

    check(adb("shell", "getprop", "ro.kernel.qemu") == "1", "Refusing a physical phone")
    check(RUNNER in adb("shell", "pm", "list", "instrumentation"), "Install the debug test APK")
    if int(adb("shell", "getprop", "ro.build.version.sdk")) >= 37:
        adb(
            "shell",
            "pm",
            "grant",
            "org.plykeep.mobile.bench",
            "android.permission.ACCESS_LOCAL_NETWORK",
        )
    with tempfile.TemporaryDirectory(prefix="dgt-android-") as name:
        root = Path(name)
        with closing(Store(root / "desktop" / "ledger.sqlite3")) as store:
            rt = Runtime(store)
            inbox = _BenchInbox(rt, args.busy)
            server, thread, _ = phone._serve(inbox, "127.0.0.1")
            try:
                test_bridge(adb, inbox)
            finally:
                inbox.stopping.set()
                server.should_exit = True
                thread.join(10)
                check(not thread.is_alive(), "Receiver did not stop")
            result = verify(store, root, args.engine, long_outage=args.busy == "auto")
            if args.busy == "auto":
                result["live_recovery_seconds"] = inbox.recovery_seconds
            statuses = [code for code, _ in inbox.attempts]
            expected = [200] * result["archives_verified"]
            if inbox.busy_at is not None:
                expected.insert(inbox.busy_at, 409)
            check(statuses == expected, f"Unexpected transfer sequence {statuses}")
            result["transfer_statuses"] = statuses
            result["live_checks"] = inbox.live_checks
            result["idle_receipts"] = [
                {"status": status, "seconds": round(at - inbox.idle_attempts[0][0], 3)}
                for at, status, _, _ in inbox.idle_attempts
            ]
            if inbox.busy_at is not None:
                rejected, received = inbox.attempts[inbox.busy_at : inbox.busy_at + 2]
                wait = received[1] - rejected[1]
                if args.busy == "auto":
                    check(wait < 90, "Automatic archive retry missed the 90-second deadline")
                else:
                    check(wait < 20, "Sync now waited for the background job")
                result["retry_seconds"] = round(wait, 3)
            print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
