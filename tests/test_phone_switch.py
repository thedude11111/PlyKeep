"""Two disposable phone journals and one local library; no devices or network."""

import hashlib
import sqlite3
import zipfile
from contextlib import ExitStack, closing

import chess

from android.app.src.main.python import mobile
from dgtledger import backup, collection, transfer
from dgtledger.library import corrected_copy
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source


def _record(recorder, line, index):
    board = chess.Board()
    for step, san in enumerate((None, *line.split())):
        if san:
            board.push_san(san)
        frame = bytes(".PRNBKQprnbkq".index(piece) for piece in cells_for(board))
        now = index * 10 + step * 2 + 1
        recorder.feed(b"\x86\0\x43" + frame, now=now)
        recorder.tick(now=now + 1)
    return recorder.finish(recorder.game_id, "*", recorder.game["revision"])


def _receive(store, path):
    with path.open("rb") as stream:
        return transfer.receive(
            store,
            stream,
            size=path.stat().st_size,
            digest=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


def _rows(store, table):
    return list(map(tuple, store.db.execute(f"SELECT * FROM {table} ORDER BY id")))


def _raw(path, game_id):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(
            "SELECT id,raw FROM chunks WHERE game_id=? ORDER BY id", (game_id,)
        ).fetchall()


def test_switch_phones_then_full_exports_preserve_games_receipts_and_corrections(tmp_path):
    """Overlapping phone row IDs must never substitute for a game's durable UID."""
    with ExitStack() as stack:
        phones = [
            stack.enter_context(closing(Store(tmp_path / name / "phone.sqlite3")))
            for name in ("Phone A", "Phone B شطرنج")
        ]
        desktop = stack.enter_context(closing(Store(tmp_path / "Windows" / "ledger.sqlite3")))
        recorders = [Recorder(phone) for phone in phones]
        cursors, receipts, archives = [], {}, {}
        sources = {}

        def deliver(index, label, previous="", automatic=True):
            phone = phones[index]
            package = tmp_path / f"phone-{index}-{label}.sqlite3"
            cursor = mobile.snapshot(phone.path, package, automatic, previous)
            data = package.read_bytes()
            report = _receive(desktop, package)
            archives[report["archive"]] = data
            for ident in report["ids"]:
                receipts[desktop.get(ident)["uid"]] = report["archive"]
            assert (desktop.path.parent / "archives" / report["archive"]).read_bytes() == data
            assert package.read_bytes() == data
            return cursor, report, package

        for index, (phone, recorder) in enumerate(zip(phones, recorders, strict=True)):
            recorder.status("connected", f"Synthetic phone {index}", now=0)
            assert _record(recorder, ("e4 e5", "d4 d5")[index], 0) == 1
            cursor, result, _ = deliver(index, "initial")
            assert result["imported"] == 1 and result["conflicts"] == 0
            cursors.append(cursor)

        # A correction has its own identity. The captured score and receipt stay intact.
        first_local = desktop.db.execute(
            "SELECT id FROM games WHERE uid=?", (cursors[0],)
        ).fetchone()[0]
        corrected_id = corrected_copy(
            desktop, first_local, desktop.get(first_local)["revision"], ["e4", "c5", "Nf3"], "*"
        )
        with desktop.transaction():
            edited = desktop.get(first_local)
            edited["notes"] = "Keep the club review and corrected continuation."
            desktop.save(edited)
            desktop.put_analysis(
                corrected_id, {"engine": "Synthetic saved review", "positions": [0, 1, 2, 3]}
            )
        correction = desktop.get(corrected_id)
        assert correction["parent_uid"] == cursors[0]

        for index, (phone, recorder) in enumerate(zip(phones, recorders, strict=True)):
            for game_index in range(1, 40):
                assert _record(recorder, ("e4 e5", "d4 d5")[index], game_index) == game_index + 1
            assert [row[0] for row in phone.db.execute("SELECT id FROM games ORDER BY id")] == list(
                range(1, 41)
            )
            for item in phone.listing():
                sources[item["uid"]] = (phone.path, item["id"])

        assert len(sources) == 80  # Both devices used every numeric ID from 1 through 40.
        unchanged = [
            backup.private_copy(phone.path, tmp_path / f"before-{index}.sqlite3").read_bytes()
            for index, phone in enumerate(phones)
        ]
        # Switch away and back while delivering only each phone's new games.
        for index in (1, 0):
            _, result, package = deliver(index, "delta", cursors[index])
            assert result["imported"] == 39 and result["skipped"] == result["conflicts"] == 0
            assert backup.verify(package)["games"] == 39

        # Re-pairing clears the cursor; a manual export also sends the full history.
        for index in (0, 1):
            _, result, package = deliver(index, "full", "", automatic=index == 0)
            assert backup.verify(package)["games"] == 40
            assert result["imported"] == 0
            assert result["skipped"] == (39 if index == 0 else 40)
            assert result["conflicts"] == (1 if index == 0 else 0)
            if index == 0:
                assert result["differences"] == [
                    {"id": first_local, "categories": ["notes and bookmarks"]}
                ]

        assert len(archives) == 6 and desktop.counts()["games"] == 81
        assert desktop.get(corrected_id) == correction
        for index, phone in enumerate(phones):
            assert (
                backup.private_copy(phone.path, tmp_path / f"after-{index}.sqlite3").read_bytes()
                == unchanged[index]
            )

        def check_library(library):
            assert library.counts()["games"] == 81
            assert library.get(corrected_id) == correction
            assert library.get(first_local)["notes"] == edited["notes"]
            assert library.analysis(corrected_id) == desktop.analysis(corrected_id)
            for uid, (source, remote_id) in sources.items():
                local_id = library.db.execute(
                    "SELECT id FROM games WHERE uid=?", (uid,)
                ).fetchone()[0]
                archive, ident = trace_source(library, local_id)
                assert ident == remote_id
                assert (
                    archive.name == receipts[uid]
                )  # Full repeats never redirect the original receipt.
                assert archive.read_bytes() == archives[archive.name]
                assert _raw(archive, ident) == _raw(source, remote_id)
                assert sensor_trace(archive, ident) == sensor_trace(source, remote_id)

        check_library(desktop)
        games, events = _rows(desktop, "games"), _rows(desktop, "events")
        saved = tmp_path / "Two phones and corrected positions.zip"
        summary = collection.bundle(desktop, saved)
        assert summary["games"] == 81 and summary["archives"] == 6
        with zipfile.ZipFile(saved) as bundle:
            for name, data in archives.items():
                assert bundle.read("archives/" + name) == data
        restored = tmp_path / "Recovered library"
        assert collection.recover(saved, restored, sha256=summary["sha256"]) == summary
        with closing(Store(restored / "ledger.sqlite3")) as recovered:
            assert _rows(recovered, "games") == games
            assert _rows(recovered, "events") == events
            check_library(recovered)
            for index in (1, 0):
                repeat = _receive(recovered, tmp_path / f"phone-{index}-full.sqlite3")
                assert repeat["imported"] == 0 and repeat["conflicts"] == (1 if index == 0 else 0)
            assert _rows(recovered, "games") == games
