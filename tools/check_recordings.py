"""Replay six pinned public captures without a connected board.

Run python tools/check_recordings.py --fetch to fetch the original fixture bytes
into memory, or --fixtures DIR to read the nine original files in one directory.
Game traces contain no wall-clock timings. Replay compresses field updates into
one burst, without clock messages or expected moves used as settling hints.
Check seven read sizes against the same moves and physical positions.
"""

import argparse
import base64
import hashlib
import io
import re
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen

import chess.pgn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.recorder import START, Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store

GAMES = (
    "https://raw.githubusercontent.com/arnsholt/dgtdriver/"
    "742c5f28c6377f94a371d2517f5e8b6033943913/src/test/resources/"
)
STARTUPS = (
    "https://raw.githubusercontent.com/NSStudent/DGTSwiftSDK/"
    "956d0ff500548fff62909af6b36f64c208b53eda/Tests/DGTSwiftSDKTests/Fixtures/"
)
SHA256 = {
    "1.inbytes": "95f3a8b6897ebbe05b642e6d3e1deb38c3b8804733790d5af5288d2df756ce1b",
    "1.uci": "f31396e08ca6e816f7a63b2822b7fb21b002225ab78105b59216b9d3a3d7047c",
    "2.inbytes": "93dfff9757cae783e3f4d3062cea589b0f2083d113cbce1eee00a39b49d104d8",
    "2.uci": "c36962a4951ec91b03b7f9c99b28c8fa5be6b04daa54a00e57e5e5e5318c697c",
    "johan.inbytes": "c7e05e852e34f2f7d3bf3cf113e530cd460fdcc97af84ba7c583d10d106edf75",
    "johan.pgn": "afcc1a7745fbf9edb1a6fef040b8103127f1ca9eebf96b3c9c026eb652f1f1aa",
    "dgt-idle.bin": "7fdc587a4d84d6f93268e7c1c5b9050e9de70e3312d89eb0c5f0092bec862460",
    "dgt-start.bin": "4ee702b975d2de37b5538114d326068260b9cc9b050e53edc442b6d681ad1561",
    "dgt-start2.bin": "efaeb07df99db104bd0075cccf0d5617d664c18092b9e9dbbcca9fa01ba8c77e",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def load(name, directory):
    base = STARTUPS if name.endswith(".bin") else GAMES
    with (directory / name).open("rb") if directory else urlopen(base + name, timeout=20) as f:
        raw = f.read(65536)
    check(hashlib.sha256(raw).hexdigest() == SHA256[name], f"Incorrect SHA-256 for {name}")
    return raw


def board_frames(data):
    """Independently filter out serial-number and clock packets before any logging."""
    offset = 0
    while offset < len(data):
        tag, hi, lo = data[offset : offset + 3]
        length = (hi << 7) | lo
        check(3 <= length <= len(data) - offset, "Invalid frame length")
        if tag in (0x86, 0x8E, 0x93):
            yield data[offset : offset + length]
        else:
            check(tag in (0x8D, 0x91, 0xA2), "Unexpected frame type")
        offset += length


def mainline(text):
    game = chess.pgn.read_game(io.StringIO(text))
    check(game and not game.errors, "Invalid PGN")
    return [m.uci() for m in game.mainline_moves()]


def physical_positions(frames, rotated):
    """Decode these fixtures independently. Every field changes one square."""
    cells = []
    for frame in frames:
        if frame[0] == 0x86:
            cells = list(frame[3:])
        elif frame[0] == 0x8E:
            cells[frame[3]] = frame[4]
        else:
            continue
        yield "".join(".PRNBKQprnbkq"[p] for p in (reversed(cells) if rotated else cells))


def replay(rec, wire, width):
    rec.status("connected", "Replay", now=0)
    for i in range(0, len(wire), width):
        rec.feed(wire[i : i + width], now=1 + i / 10000)
    if rec.gesture.pending:
        # Upstream has no periodic dumps. Simulate a poll during the hold
        # and a fresh response after five seconds of unchanged kings.
        response = b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(x) for x in rec.raw)
        rec.feed(response, now=5)
        rec.tick(now=7.5)
        check(rec.gesture.pending and rec.dump_request.is_set(), "Missing result refresh")
        rec.feed(response, now=7.9)
    rec.tick(now=8)


def check_game(tmp, name, count, directory):
    lines = load(name + ".inbytes", directory).splitlines()
    data = b"".join(base64.b64decode(line, validate=True) for line in lines if line.strip())
    frames = list(board_frames(data))
    wire = b"".join(frames)
    rotated = name == "2"
    positions = list(physical_positions(frames, rotated))
    if name == "johan":
        expected = mainline(load("johan.pgn", directory).decode())
        result = "1-0"
    else:
        expected = re.findall(
            r"\b[a-h][1-8][a-h][1-8][nbrq]?\b", load(name + ".uci", directory).decode()
        )
        result = "*"
    check(len(expected) == count, f"{name}: wrong fixture length")
    # Header, field and dump lengths, split packets, and a whole game in one read.
    for width in (1, 3, 5, 23, 67, 256, len(wire)):
        with closing(Store(tmp / f"{name}-{width}.db")) as store:
            rec = Recorder(store)
            replay(rec, wire, width)
            label = f"{name} at {width} bytes/read"
            check(store.counts()["games"] == 1 and not rec.bad_frames, f"{label}: capture damaged")
            game = store.get(rec.game_id or rec.last_game_id)
            check(game["moves"] == expected, f"{label}: wrong move sequence")
            check(game["rotated"] == rotated, f"{label}: wrong orientation")
            check_score(game, expected, result, label)
            # Replay only opens completed games. Finish any open captures
            # after checking their original live state.
            if game["live"]:
                rec.finish(game["id"], "*", game["revision"])
            check_positions(sensor_trace(store.path, game["id"]), positions, count, label)
    print(
        f"{name}: {count} plies, orientation, result, PGN and {len(positions)} positions verified"
    )


def check_score(game, expected, result, name):
    check(game["result"] == result and game["live"] == (result == "*"), f"{name}: wrong result")
    pgn = export_pgn(game)
    saved = parse_pgn(pgn)[0]
    check(saved["moves"] == mainline(pgn) == expected, f"{name}: wrong PGN moves")
    check(saved["result"] == result, f"{name}: wrong PGN result")


def check_positions(trace, expected, count, label):
    steps = trace["steps"]
    observed = [s["cells"] for s in steps if s["kind"] in ("dump", "lift", "place", "replace")]
    plies = [s["ply"] for s in steps if s["kind"] == "move"]
    check(not trace["gaps"], f"{label}: unexpected gap")
    check(len(observed) == trace["readings"] == len(expected), f"{label}: wrong sensor count")
    for i, (actual, wanted) in enumerate(zip(observed, expected), 1):
        check(actual == wanted, f"{label}: wrong position at reading {i}")
    check(plies == list(range(1, count + 1)), f"{label}: wrong move landmarks")


def check_startup(rec, name, directory):
    frames = list(board_frames(load(name + ".bin", directory)))
    rec.feed(b"".join(frames), now=0.10)
    check(rec.raw is None and not rec.armed, f"{name}: accepted stale startup data")
    # Simulate a fresh response by resending the last observed full dump.
    snapshot = next(frame for frame in reversed(frames) if frame[0] == 0x86)
    rec.feed(snapshot, now=1)
    rec.tick(now=3)
    armed = name != "dgt-start"
    check(rec.physical == (START if armed else "." * 64), f"{name}: wrong fresh position")
    check(rec.armed == armed and rec.store.counts()["games"] == 0, f"{name}: false game")
    print(f"{name}: startup quarantine and simulated fresh dump verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--fetch", action="store_true", help="Load pinned files from GitHub")
    source.add_argument("--fixtures", type=Path, help="Read unmodified original files locally")
    args = parser.parse_args()
    games = {"1": 57, "2": 99, "johan": 43}
    with tempfile.TemporaryDirectory(prefix="dgt-check-") as tmp:
        for name, count in games.items():
            check_game(Path(tmp), name, count, args.fixtures)
        for name in ["dgt-start", "dgt-start2", "dgt-idle"]:
            with closing(Store(Path(tmp) / f"{name}.db")) as store:
                rec = Recorder(store, "fixture")
                rec.status("connected", "Replay", now=0)
                check_startup(rec, name, args.fixtures)
    print(
        "Verified 199 plies at seven read sizes and three startups. Hardware and timing untested."
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"Recording check failed. {exc}")
