"""Game library operations. The original imported score is kept independently."""

import hashlib
import json
import time
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import chess

from .notation import correction_move, export_pgn, parse_pgn
from .reconcile import cells_for
from .recorder import Recorder
from .store import Store, new_game, utc

_DEMO = "sample:queen-sacrifice-v1"


def import_pgn(store, text):
    records = parse_pgn(text)
    return _save_import(store, hashlib.sha256(text.encode()).hexdigest(), enumerate(records))


def _save_import(store, fingerprint, indexed_records):
    """Keep the original file and zero-based game ordinal as the import identity."""
    added = []
    existing = []
    with store.transaction():
        for index, record in indexed_records:
            origin = f"pgn:{fingerprint}:{index}"
            if found := store.find_origin(origin):
                existing.append(found["id"])
                continue
            game = store.insert(new_game("import", **record, ended=utc()), origin=origin)
            store.event("imported", game["id"], plies=len(game["moves"]))
            added.append(game["id"])
    return {"imported": len(added), "skipped": len(existing), "ids": added + existing}


def edit_game(runtime, game_id, revision, fields):
    store = runtime.store
    with store.lock:
        with store.transaction():
            game = store.get(game_id)
            if revision != game["revision"]:
                raise ValueError("Game changed. Reopen the score to edit the latest version.")
            if game["live"] and fields.get("result", "*") != "*":
                raise ValueError("Use Finish game to record the result.")
            if game.get("draft"):
                raise ValueError("Confirm a recovered game before editing the details.")
            old = {key: game.get(key) for key in fields if game.get(key) != fields[key]}
            game.update(fields)
            export_pgn(game)  # Check legal result, date and headers before persisting.
            store.save(game)
            store.event("edited", game_id, previous=old)
        if game["live"]:
            runtime.rec.game = game
    return game["revision"]


def corrected_copy(store, game_id, revision, moves, result):
    with store.transaction():
        prior = store.get(game_id)
        if prior["live"] or revision != prior["revision"]:
            raise ValueError("Select an unchanged, finished game.")
        board = chess.Board(prior["start_fen"])
        line = []
        for token in moves:
            if board.is_game_over():
                raise ValueError("Move after end of game")
            move = correction_move(board, token)
            if not move:
                raise ValueError("Illegal empty move")
            line.append(move.uci())
            board.push(move)
        if not line and prior.get("draft"):
            raise ValueError("Enter at least one confirmed move.")
        if line == prior["moves"] and not prior.get("draft"):
            raise ValueError("No moves changed. Use Game details to edit the result.")
        fields = {
            k: prior[k]
            for k in ("white", "black", "date", "round", "event", "site", "notes", "start_fen")
        }
        record = new_game(
            "correction", **fields, moves=line, result=result, ended=utc(), parent_uid=prior["uid"]
        )
        export_pgn(record)
        content = {"parent_uid": prior["uid"], "moves": line, "result": result, **fields}
        base = "edit:" + hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
        origin = base
        while found := store.find_origin(origin):
            if all(found[k] == v for k, v in content.items()):
                return found["id"]
            origin = f"{base}:{found['id']}"
        game = store.insert(record, origin=origin)
        store.event("corrected_copy", game["id"], original=game_id)
        return game["id"]


@contextmanager
def _example_journal():
    """Drive the normal USB decoder in isolation. Never add samples to a real trace."""
    with TemporaryDirectory() as tmp, closing(Store(Path(tmp) / "sample.db")) as fixture:
        rec = Recorder(fixture)
        b = chess.Board()
        codes = ".PRNBKQprnbkq"
        rec.status("connected", "Example", now=0)
        rec.feed(b"\x86\x00\x43" + bytes(codes.index(s) for s in cells_for(b)), now=1)
        for n, text in enumerate(
            [
                "e4",
                "e5",
                "Nf3",
                "d6",
                "Bc4",
                "Bg4",
                "Nc3",
                "g6",
                "Nxe5",
                "Bxd1",
                "Bxf7+",
                "Ke7",
                "Nd5#",
            ],
            2,
        ):
            move = b.parse_san(text)
            # No castling or en passant in this fixed teaching line.
            origin = chess.square_mirror(move.from_square)
            dest = chess.square_mirror(move.to_square)
            rec.feed(bytes([0x8E, 0, 5, origin, 0]), now=n)
            if b.is_capture(move):
                rec.feed(bytes([0x8E, 0, 5, dest, 0]), now=n)
            b.push(move)
            rec.feed(bytes([0x8E, 0, 5, dest, codes.index(cells_for(b)[dest])]), now=n)
            rec.tick(now=n + 0.6)
        game = fixture.get(rec.last_game_id)
        if game["moves"] != [m.uci() for m in b.move_stack] or game["result"] != b.result():
            raise RuntimeError("Sample replay failed")
        yield fixture, game


def example_readings(store: Store, saved: dict):
    """Recreate the teaching line rather than reading the user's physical recordings."""
    from .sensor_trace import sensor_trace

    with store.lock:
        source = store.find_origin(_DEMO)
        if not source or source["id"] != saved["id"] or saved["live"]:
            raise ValueError("This example has no simulated recording.")
    with _example_journal() as (fixture, game):
        if game["moves"] != saved["moves"] or game["start_fen"] != saved["start_fen"]:
            raise ValueError("The example has changed. No matching simulated recording.")
        report = sensor_trace(fixture.path, game["id"])
        for step in report["steps"]:
            step["at"] = None  # Simulated readings have no real observation time.
        return report


def example(store: Store):
    """Keep only the example game in the main library, never synthetic USB traffic."""
    with store.lock:
        if prior := store.find_origin(_DEMO):
            return prior["id"]
    with _example_journal() as (_, game):
        game.update(
            source="sample",
            event="The queen sacrifice",
            site="Example",
            times=[],
            date="????.??.??",
            notes="A sample recording. Go to move five and see what happens if Black takes the queen.",
        )
        with store.transaction():
            if existing := store.find_origin(_DEMO):
                return existing["id"]
            inserted = store.insert(game, origin=_DEMO)
            store.event("example", inserted["id"], now=time.monotonic())
            return inserted["id"]
