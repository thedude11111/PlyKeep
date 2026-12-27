"""Actual recorder process exits. Only the spawned child exits abruptly."""

import os
from contextlib import closing
from multiprocessing import get_context

import pytest

from dgtledger.backup import verify
from dgtledger.drafts import choices_for
from dgtledger.library import corrected_copy
from dgtledger.notation import export_pgn
from dgtledger.recorder import Recorder, board_for
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.timeline import iter_timeline

START = "rnbqkbnrpppppppp................................PPPPPPPPRNBQKBNR"
E4 = START[:36] + "P" + START[37:52] + "." + START[53:]
E4_E5 = E4[:12] + "." + E4[13:28] + "p" + E4[29:]


def dump(layout):
    # Reverse physical orientation to catch an interrupted orientation change.
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(p) for p in layout[::-1])


def _interrupt(path, target, before):
    store = Store(path)
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store.db.execute("PRAGMA synchronous").fetchone()[0] == 2
    rec = Recorder(store)
    rec.status("connected", "Synthetic board", now=0)
    rec.feed(dump(START), now=1)
    if target == "live":
        rec.feed(dump(E4), now=2)
        rec.tick(now=2.6)
    else:
        rec.feed(dump(E4_E5), now=2)
        if target == "finish":
            rec.tick(now=2.6)
            rec.feed(dump(START), now=3)

    def stop_before_commit(statement):
        if statement == "COMMIT":
            os._exit(41)

    if before:
        store.db.set_trace_callback(stop_before_commit)
    if target == "live":
        rec.feed(dump(E4_E5), now=3)
    elif target == "draft":
        rec.tick(now=2.6)
    else:
        rec.tick(now=5)
    os._exit(42)


@pytest.mark.parametrize("target", ["live", "draft", "finish"])
@pytest.mark.parametrize("before", [True, False], ids=["before-commit", "after-commit"])
def test_abrupt_exit_preserves_one_recoverable_line(tmp_path, target, before):
    path = tmp_path / "trial.db"
    child = get_context("spawn").Process(target=_interrupt, args=(path, target, before))
    child.start()
    child.join(timeout=20)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail("Synthetic capture subprocess did not finish")
    assert child.exitcode == (41 if before else 42)
    assert verify(path)["integrity_check"] == "ok"
    expected = [START, E4] if target == "live" else [START, E4_E5]
    if target == "finish":
        expected.append(START)
    if target == "live" and not before:
        expected.append(E4_E5)
    assert [bytes.fromhex(row["hex"]) for row in iter_timeline(path) if row["type"] == "rx"] == [
        dump(layout) for layout in expected
    ]
    with closing(Store(path)) as store:
        if target == "draft":
            assert bool(store.setting("draft")) is not before
        elif target == "finish":
            assert bool(store.setting("draft")) is before
        runtime = Runtime(store)
        assert runtime.blocked == (target != "finish" or before)
        rec = runtime.rec
        rec.status("connected", "Restart", now=0)
        rec.feed(dump(START if target == "finish" else E4_E5), now=1)
        rec.tick(now=3)
        if target != "finish":
            rec.finish(
                rec.game_id, "*", rec.game["revision"] if rec.game else 0, draft_key=rec.draft_key()
            )
        assert not store.active() and not store.setting("draft") and len(store.listing()) == 1
        game = store.get(1)
        assert game["rotated"] and game["flags"]
        if target != "live":
            (choice,) = choices_for(board_for(game), game["draft"])
            copy = corrected_copy(store, game["id"], game["revision"], choice["line"], "*")
            assert store.get(1) == game
            game = store.get(copy)
        assert game["moves"] == ["e2e4", "e7e5"]
        assert export_pgn(game).rstrip().endswith("1. e4 e5 *")


def test_reconnected_pending_move_keeps_original_observation(tmp_path, monkeypatch):
    first = "2026-01-01T12:00:00.000+00:00"
    with closing(Store(tmp_path / "pending.db")) as store:
        rec = Recorder(store)
        rec.status("connected", "Synthetic board", now=0)
        rec.feed(dump(START), now=1)
        with monkeypatch.context() as patch:
            patch.setattr("dgtledger.recorder.utc", lambda: first)
            rec.feed(dump(E4), now=2)
        rec.status("disconnected", "Gap", now=2.1)
        rec.status("connected", "Reconnected", now=5)
        rec.feed(dump(E4), now=6)
        rec.tick(now=6.6)
        assert rec.game["flags"]
        assert rec.game["started"] == rec.game["times"][0]["at"] == first
