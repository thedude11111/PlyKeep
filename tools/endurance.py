"""Timed capture soak using synthetic sensor data only. Run as python -m tools.endurance."""

import argparse
import json
import tempfile
import time
from pathlib import Path

import chess

from dgtledger.backup import snapshot, verify
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.reconcile import cells_for
from dgtledger.runtime import Runtime
from dgtledger.store import Store

LINES = [
    "e4 e5 Nf3 Nc6 Bc4 Bc5 O-O Nf6 d3 d6 Nc3 O-O Bg5 h6 Bh4 g5 Nxg5 hxg5 Bxg5",
    "e4 a6 e5 d5 exd6 cxd6 d4 Nf6 Nf3 g6 Bc4 Bg7 O-O O-O",
    "f3 e5 g4 Qh4#",
    "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O Nf3 Nbd7 Rc1 c6 Bd3 dxc4 Bxc4 b5 Bd3",
]
CODES = ".PRNBKQprnbkq"


def wire(board, rotated):
    data = cells_for(board)
    return data[::-1] if rotated else data


def dump(board, rotated):
    return b"\x86\x00\x43" + bytes(CODES.index(s) for s in wire(board, rotated))


def exercise(folder, games, interval):
    start = time.monotonic()
    path = folder / "soak.sqlite3"
    total = interruptions = points = 0
    store = Store(path)
    service = Runtime(store)
    service.start()
    last = None
    try:
        for n in range(games):
            if n and n % 5 == 0:
                service.close()
                store.close()
                store = Store(path)
                service = Runtime(store)
                service.start()
            rec = service.rec
            if not n or n % 5 == 0:
                rec.status("connected", "simulated")
                time.sleep(0.72)
            b = chess.Board()
            rotated = bool(n % 2)
            rec.feed(dump(b, rotated))
            if not rec.armed:
                raise AssertionError(f"Not armed at game {n}")
            line = LINES[n % len(LINES)].split()
            for i, san in enumerate(line):
                target = start + interval * (n + (i + 1) / (len(line) + 1))
                while time.monotonic() < target:
                    time.sleep(min(3, max(0, target - time.monotonic())))
                    rec.feed(dump(b, rotated))
                prior = wire(b, rotated)
                b.push_san(san)
                current = wire(b, rotated)
                packets = [
                    bytes((0x8E, 0, 5, j, CODES.index(sym)))
                    for j, sym in enumerate(current)
                    if sym != prior[j]
                ]
                if i % 2:
                    packets.reverse()
                for pkt in packets:
                    rec.feed(pkt[:2])
                    rec.feed(pkt[2:])
                    time.sleep(0.04)
                time.sleep(0.27)
                rec.feed(dump(b, rotated))
                time.sleep(0.35)
                actual = store.get(rec.game_id or rec.last_game_id)
                if service.failure or actual["moves"] != [m.uci() for m in b.move_stack]:
                    raise AssertionError((n, i, service.failure, rec.state()))
                if n % 3 == 1 and i == 2 and rec.game:
                    rec.feed(b"\x8e\x00")
                    rec.status("disconnected", "simulated unplug")
                    time.sleep(0.5)
                    rec.status("connected", "simulated reconnect")
                    rec.feed(dump(chess.Board(), rotated))  # stale startup junk
                    time.sleep(0.72)
                    rec.feed(dump(b, rotated))
                    interruptions += 1
                if i == 1 and n % 4 == 0:
                    snap = snapshot(path, folder / f"midgame-{n}.db")
                    if verify(snap)["games"] != n + 1:
                        raise AssertionError("Inconsistent snapshot")
                    points += 1
                total += 1
            if rec.game:
                rec.finish(rec.game_id, "*", rec.game["revision"])
            last = store.get(rec.last_game_id)
            if parse_pgn(export_pgn(last))[0]["moves"] != [m.uci() for m in b.move_stack]:
                raise AssertionError(f"PGN mismatch at {n}")
            print(
                json.dumps(
                    {
                        "seconds": round(time.monotonic() - start, 2),
                        "plies": total,
                        "disconnects": interruptions,
                        "backups": points,
                        **store.counts(),
                    }
                ),
                flush=True,
            )
        print(
            json.dumps(
                {
                    "done": True,
                    "verification": verify(path),
                    "seconds": round(time.monotonic() - start, 2),
                    "plies": total,
                    "disconnects": interruptions,
                    "backups": points,
                }
            ),
            flush=True,
        )
    finally:
        service.close()
        store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--games", type=int, default=4)
    parser.add_argument("--seconds-per-game", type=int, default=60)
    args = parser.parse_args()
    if args.games < 1 or args.seconds_per_game < 30:
        parser.error("Use at least one game and at least 30 s per game.")
    for line in LINES:
        b = chess.Board()
        for san in line.split():
            b.push_san(san)
    with tempfile.TemporaryDirectory(prefix="dgt-ledger-soak-") as folder:
        exercise(Path(folder), args.games, args.seconds_per_game)
