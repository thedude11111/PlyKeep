"""Exercise the library with disposable SQLite files and synthetic board traffic."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from dgtledger.library import corrected_copy, edit_game, example, import_pgn
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.recorder import START, board_for
from dgtledger.runtime import Runtime
from dgtledger.store import Store

FIRST = (
    '\ufeff[Event "Friendly"]\r\n[White "Zoë"]\r\n[Black "نديم"]\r\n'
    '[Date "2026.12.01"]\r\n[Round "4"]\r\n[Extra "Preserve this"]\r\n\r\n'
    "{Before the game} 1. e4 {[%clk 0:05:00]} e5 *\r\n\r\n"
)
BLACK_TURN = (
    '[SetUp "1"]\n[FEN "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"]\n'
    "\n7... dxe3 8. fxe3 *\n"
)


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "disposable.sqlite3")) as ledger:
        yield ledger


def start_game(store):
    runtime = Runtime(store)
    rec = runtime.rec
    rec.status("connected", "Fixture", now=0)
    rec.feed(b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in START), now=1)
    rec.feed(bytes.fromhex("8e00053400 8e00052401"), now=2)  # e2-e4
    rec.tick(now=2.6)
    return runtime


def test_batch_reimport_preserves_originals_and_later_edits(tmp_path):
    path = tmp_path / "import.sqlite3"
    batch = FIRST + BLACK_TURN
    with closing(Store(path)) as store:
        imported = import_pgn(store, batch)
        first, second = imported["ids"]
        assert imported["imported"] == 2 and imported["skipped"] == 0
        edit_game(Runtime(store), first, 0, {"white": "Edited", "notes": "Review later"})
        before = store.counts()

    with closing(Store(path)) as store:
        assert import_pgn(store, batch) == {"imported": 0, "skipped": 2, "ids": [first, second]}
        a, b = store.get(first), store.get(second)
        assert a["original"] == FIRST and b["original"] == BLACK_TURN
        assert a["white"] == "Edited" and a["notes"] == "Review later"
        assert a["black"] == "نديم" and b["moves"] == ["d4e3", "f2e3"]
        assert not a["live"] and not b["live"] and store.counts() == before


def test_file_identity_preserves_distinct_occurrences(store):
    # Identical scores can be different games. Exact reuploads identify a file
    # and ordinal, while a changed input file is a separate source.
    game = "1. d4 d5 *\n\n"
    first, second = import_pgn(store, game * 2)["ids"]
    third = import_pgn(store, game)["ids"][0]
    assert len({store.get(i)["uid"] for i in (first, second, third)}) == 3
    assert import_pgn(store, game * 2)["ids"] == [first, second]
    assert store.counts()["games"] == 3


@pytest.mark.parametrize("bad", ["1. e5 *", "1. d4 d5", "1. d4 (1. e4) d5 *", "*"])
def test_invalid_second_score_never_commits_the_first(store, bad):
    prior = import_pgn(store, "1. c4 *")
    before = store.counts()
    with pytest.raises(ValueError, match="Game 2"):
        import_pgn(store, FIRST + bad)
    assert store.counts() == before
    assert store.get(prior["ids"][0])["moves"] == ["c2c4"]


def test_database_error_aborts_batch_and_events_together(store):
    store.db.execute(
        "CREATE TRIGGER bulk_failure BEFORE INSERT ON events WHEN NEW.game_id = 2 "
        "BEGIN SELECT RAISE(ABORT, 'fixture fault'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="fixture fault"):
        import_pgn(store, FIRST + BLACK_TURN)
    assert store.listing() == [] and store.events() == []


def test_metadata_changes_keep_engine_review_and_original_history(store):
    runtime = Runtime(store)
    ident = import_pgn(store, FIRST)["ids"][0]
    with store.transaction():
        store.put_analysis(ident, {"engine": "Fixture", "positions": []})
    before = store.get(ident)
    edited = {"white": "Revised", "date": "2026.12.02", "result": "1/2-1/2"}
    version = edit_game(runtime, ident, before["revision"], edited)
    after = store.get(ident)
    assert version == before["revision"] + 1
    assert after == dict(before, revision=version, **edited)
    assert store.analysis(ident)["engine"] == "Fixture"
    assert store.events(ident)[0]["detail"]["previous"] == {
        "white": "Zoë",
        "date": "2026.12.01",
        "result": "*",
    }
    assert parse_pgn(export_pgn(after))[0]["result"] == "1/2-1/2"
    with pytest.raises(ValueError):
        edit_game(runtime, ident, before["revision"], {"black": "Stale edit"})
    assert store.get(ident) == after


@pytest.mark.parametrize("fields", [{"date": "2026.02.29"}, {"result": "1-0"}, {"site": "X" * 256}])
def test_bad_metadata_rolls_back_all_changes(store, fields):
    ident = import_pgn(store, "1.f3 e5 2.g4 Qh4# 0-1")["ids"][0]
    before, events = store.get(ident), store.events()
    with pytest.raises(ValueError):
        edit_game(Runtime(store), ident, 0, {"white": "Other", **fields})
    assert store.get(ident) == before and store.events() == events


def test_live_metadata_change_survives_pending_reply_and_rejects_stale_edits(store):
    runtime = start_game(store)
    rec = runtime.rec
    first = store.active()
    ident = first["id"]
    rec.feed(bytes.fromhex("8e00050c00 8e00051c07"), now=3)  # e7-e5 before settle
    version = edit_game(runtime, ident, first["revision"], {"white": "Current", "result": "*"})
    assert rec.game == store.active()
    rec.tick(now=3.6)
    assert rec.game["moves"] == ["e2e4", "e7e5"] and rec.game["white"] == "Current"
    with pytest.raises(ValueError):
        edit_game(runtime, ident, version, {"white": "Old"})
    current = store.active()
    with pytest.raises(ValueError):
        edit_game(runtime, ident, current["revision"], {"result": "1-0"})
    with pytest.raises(ValueError):
        corrected_copy(store, ident, current["revision"], ["d4"], "1-0")
    assert rec.game == store.active() == current
    rec.finish(ident, "1/2-1/2", current["revision"])
    assert store.get(ident)["white"] == "Current"


def test_failed_live_edit_does_not_leak_into_next_move(store):
    runtime = start_game(store)
    before = store.active()
    store.db.execute(
        "CREATE TRIGGER edit_failure BEFORE INSERT ON events WHEN NEW.kind = 'edited' "
        "BEGIN SELECT RAISE(ABORT, 'fixture fault'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        edit_game(runtime, before["id"], before["revision"], {"white": "Uncommitted"})
    assert runtime.rec.game == store.active() == before
    runtime.rec.feed(bytes.fromhex("8e00050c00 8e00051c07"), now=3)
    runtime.rec.tick(now=3.6)
    assert store.active()["white"] == before["white"]
    assert store.active()["moves"] == ["e2e4", "e7e5"]


def test_correction_preserves_parent_and_custom_setup_without_reusing_analysis(store):
    ident = import_pgn(store, BLACK_TURN)["ids"][0]
    with store.transaction():
        store.put_analysis(ident, {"engine": "Prior"})
    before = store.get(ident)
    correction = corrected_copy(store, ident, 0, ["dxe3", "dxe3"], "*")
    assert corrected_copy(store, ident, 0, ["d4e3", "d2e3"], "*") == correction
    child = store.get(correction)
    assert child["source"] == "correction" and child["parent_uid"] == before["uid"]
    assert child["uid"] != before["uid"] and child["start_fen"] == before["start_fen"]
    assert child["moves"] == ["d4e3", "d2e3"] and "original" not in child
    assert not child["analysed"] and store.analysis(correction) is None
    assert store.get(ident) == before and store.analysis(ident)["engine"] == "Prior"
    assert parse_pgn(export_pgn(child))[0]["moves"] == child["moves"]
    assert len(store.events(correction)) == 1


@pytest.mark.parametrize("edit_target", ["parent", "copy"])
def test_repeated_correction_reflects_current_metadata_and_requested_result(store, edit_target):
    runtime = Runtime(store)
    ident = import_pgn(store, FIRST)["ids"][0]
    moves = ["e4", "c5"]
    first = corrected_copy(store, ident, 0, moves, "1-0")
    if edit_target == "parent":
        edit_game(runtime, ident, 0, {"white": "Revised"})
    else:
        edit_game(runtime, first, 0, {"result": "0-1"})
    parent, prior = store.get(ident), store.get(first)
    second = corrected_copy(store, ident, parent["revision"], moves, "1-0")
    assert store.get(second)["result"] == "1-0"
    assert store.get(second)["white"] == parent["white"]
    assert store.get(first) == prior and store.get(ident) == parent
    assert corrected_copy(store, ident, parent["revision"], moves, "1-0") == second


@pytest.mark.parametrize(
    ("line", "result"),
    [
        ("e4 e5", "1-0"),  # Metadata-only changes belong in the original details.
        ("", "*"),
        ("e4 --", "*"),
        ("e4 e6 Qe2 e5 Qe3 e5", "*"),
        ("d4# d5+", "*"),  # A fabricated check or mate must not silently disappear.
        ("f3 e5 g4 Qh4# a3", "0-1"),
        ("f3 e5 g4 Qh4#", "1-0"),
    ],
)
def test_invalid_correction_never_alters_original(store, line, result):
    ident = import_pgn(store, FIRST)["ids"][0]
    before, events = store.get(ident), store.events()
    with pytest.raises(ValueError):
        corrected_copy(store, ident, 0, line.split(), result)
    assert store.listing()[0]["id"] == ident and store.counts()["games"] == 1
    assert store.get(ident) == before and store.events() == events


def test_stale_correction_is_rejected_before_creating_copy(store):
    ident = import_pgn(store, FIRST)["ids"][0]
    edit_game(Runtime(store), ident, 0, {"event": "Revised"})
    with pytest.raises(ValueError):
        corrected_copy(store, ident, 0, ["e4", "c5"], "*")
    assert store.counts()["games"] == 1


def test_sample_is_idempotent_and_never_simulates_input_in_live_journal(store):
    runtime = start_game(store)
    live = store.active()
    before = store.counts()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(example, [store, store])
    assert first == second == example(store)
    sample = store.get(first)
    assert sample["source"] == "sample" and not sample["live"]
    assert board_for(sample).is_checkmate() and sample["result"] == "1-0"
    assert store.counts() == {
        "chunks": before["chunks"],
        "events": before["events"] + 1,
        "games": before["games"] + 1,
    }
    assert store.active() == runtime.rec.game == live
