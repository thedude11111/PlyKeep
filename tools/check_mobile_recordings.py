"""Replay pinned public games through the Android Python USB entry point, offline.

Use --fixtures DIR with the unmodified files accepted by check_recordings.py.
Only board/version frames reach the phone journal: public USB identity and clock
packets are filtered before replay. No network, Android SDK or device is needed.
This compresses untimed captures; it does not validate USB hardware or timing.
"""

import argparse
import array
import base64
import re
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from android.app.src.main.python import mobile
from dgtledger.sensor_trace import sensor_trace
from tools.check_recordings import (
    board_frames,
    check,
    check_positions,
    check_score,
    load,
    mainline,
    physical_positions,
)


def filtered_capture(name, directory):
    """Reusable identity-free USB input, validated against the pinned source hash."""
    lines = load(name + ".inbytes", directory).splitlines()
    data = b"".join(base64.b64decode(line, validate=True) for line in lines if line.strip())
    return b"".join(board_frames(data))


def replay(phone, wire, width, clock):
    """Drive the same connect/sent/receive/step boundary called by Java."""
    phone.connect()
    phone.sent(mobile.VERSION)
    clock[0] = 0.16
    check(phone.step() == mobile.FIELDS, "Missing field-stream request")
    phone.sent(mobile.FIELDS)
    clock[0] = 0.82
    check(phone.step() == mobile.DUMP, "Missing fresh-dump request")
    phone.sent(mobile.DUMP)
    received = bytearray()

    def receive(data):
        received.extend(data)
        # Java supplies signed bytes. Exercise the actual memoryview conversion.
        phone.receive(array.array("b", data))

    for offset in range(0, len(wire), width):
        clock[0] = 1 + offset / 10000
        receive(wire[offset : offset + width])
    if phone.rec.gesture.pending:
        # These captures have no periodic polls. Supply the same explicit result
        # refresh as the desktop validator, without using expected moves.
        response = b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(x) for x in phone.rec.raw)
        clock[0] = 5
        receive(response)
        clock[0] = 7.5
        check(phone.step() == mobile.DUMP, "Missing result refresh request")
        check(phone.rec.gesture.pending, "Result accepted before fresh dump")
        phone.sent(mobile.DUMP)
        clock[0] = 7.9
        receive(response)
    clock[0] = 8
    phone.step()
    return bytes(received)


def check_game(tmp, name, count, directory):
    wire = filtered_capture(name, directory)
    rotated = name == "2"
    positions = list(physical_positions(list(board_frames(wire)), rotated))
    if name == "johan":
        expected = mainline(load("johan.pgn", directory).decode())
        result = "1-0"
    else:
        expected = re.findall(
            r"\b[a-h][1-8][a-h][1-8][nbrq]?\b", load(name + ".uci", directory).decode()
        )
        result = "*"
    check(len(expected) == count, f"{name}: wrong fixture length")
    for width in (1, 3, 5, 23, 67, 256, len(wire)):
        clock = [0.0]
        with (
            patch.object(mobile.time, "monotonic", side_effect=lambda clock=clock: clock[0]),
            closing(mobile.Ledger(tmp / f"{name}-{width}.db")) as phone,
        ):
            received = replay(phone, wire, width, clock)
            store, rec = phone.store, phone.rec
            label = f"mobile {name} at {width} bytes/read"
            check(store.counts()["games"] == 1 and not rec.bad_frames, f"{label}: damage")
            game = store.get(rec.game_id or rec.last_game_id)
            check(game["moves"] == expected, f"{label}: wrong legal moves")
            check(game["rotated"] == rotated, f"{label}: wrong orientation")
            check_score(game, expected, result, label)
            logged = b"".join(
                row[0] for row in store.db.execute("SELECT raw FROM chunks ORDER BY id")
            )
            check(logged == received, f"{label}: RX journal bytes changed")
            if game["live"]:
                rec.finish(game["id"], "*", game["revision"])
            check_positions(sensor_trace(store.path, game["id"]), positions, count, label)
    print(f"{name}: {count} plies, orientation, PGN, {len(positions)} positions and exact RX bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", required=True, type=Path, help="Pinned original public files")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dgt-mobile-check-") as tmp:
        for name, count in {"1": 57, "2": 99, "johan": 43}.items():
            check_game(Path(tmp), name, count, args.fixtures)
    print("Verified 199 public plies through mobile.py at seven read sizes. Hardware untested.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"Mobile recording check failed. {exc}")
