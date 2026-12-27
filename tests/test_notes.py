"""Position notes on disposable games and synthetic engine scores."""

import sqlite3
from contextlib import closing
from io import StringIO

import chess.pgn
import pytest

from dgtledger import notes
from dgtledger.library import edit_game, import_pgn
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.notes import MAX_NOTE_CHARS, save_note, validate_notes
from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game

SOURCE = "{Practice} 1. f3 {[%clk 0:04:52]} e5 2. g4 Qh4# 0-1\r\n"
REVIEW = {
    "engine": "Stockfish",
    "positions": [
        {"ply": 0, "cp": 10, "depth": 8, "best": "e2e4"},
        {"ply": 1, "cp": -40, "depth": 9},
        {"ply": 2, "cp": -47, "depth": 12},
        {"ply": 3, "mate": -1},
        {"ply": 4, "mate": 0},
    ],
}


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "disposable.sqlite3")) as ledger:
        yield ledger


def test_reopen_reimport_and_clear_leave_original_and_engine_intact(tmp_path):
    path = tmp_path / "notes.sqlite3"
    with closing(Store(path)) as store:
        game_id = import_pgn(store, SOURCE)["ids"][0]
        with store.transaction():
            store.put_analysis(game_id, REVIEW)
        assert save_note(store, game_id, 0, 0, "  Check the centre. ", False) == 1
        assert save_note(store, game_id, 1, 4, "", True) == 2
        assert save_note(store, game_id, 2, 4, "  ", True) == 2
        assert edit_game(Runtime(store), game_id, 2, {"notes": "Training"}) == 3
    with closing(Store(path)) as store:
        assert import_pgn(store, SOURCE)["skipped"] == 1
        game = store.get(game_id)
        assert game["original"] == SOURCE and game["notes"] == "Training"
        assert game["annotations"] == {
            "0": {"text": "Check the centre.", "starred": False},
            "4": {"text": "", "starred": True},
        }
        with pytest.raises(ValueError, match="changed"):
            save_note(store, game_id, 2, 4, "Outdated", False)
        assert store.get(game_id) == game
        assert save_note(store, game_id, 3, 4, "", False) == 4
        assert save_note(store, game_id, 4, 0, "  \n\t", False) == 5
        assert "annotations" not in store.get(game_id)
        assert store.analysis(game_id) == REVIEW
        history = [e["detail"] for e in store.events(game_id) if e["kind"] == "note"]
        assert len(history) == 4
        assert history[0] == {"ply": 0, "previous": game["annotations"]["0"]}


def test_note_write_and_event_are_atomic(store):
    game_id = import_pgn(store, SOURCE)["ids"][0]
    store.db.execute(
        "CREATE TRIGGER event_fault BEFORE INSERT ON events WHEN NEW.kind='note' "
        "BEGIN SELECT RAISE(ABORT, 'test fault'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="test fault"):
        save_note(store, game_id, 0, 1, "Not saved", True)
    assert store.get(game_id)["revision"] == 0 and "annotations" not in store.get(game_id)


@pytest.mark.parametrize("case", ["live", "draft", "empty"])
def test_unfinished_or_uncertain_scores_stay_untouched(store, case):
    item = new_game(moves=[] if case == "empty" else ["e2e4"])
    if case == "draft":
        item["draft"] = {"paths": [{"moves": ["c7c5"]}]}
    with store.transaction():
        before = store.insert(item, live=case == "live")
    with pytest.raises(ValueError, match="finished"):
        save_note(store, before["id"], 0, 0, "Pending", True)
    assert store.get(before["id"]) == before and not store.events()


@pytest.mark.parametrize(
    ("ply", "text", "starred"),
    [
        (-1, "", True),
        (5, "", True),
        (False, "middle", False),
        (1.0, "", True),
        (1, 123, True),
        (1, "ok", 1),
        (1, "ok", "false"),
        (1, "n\x00ul", True),
        (1, "\ud800", False),
        (1, "a" * (MAX_NOTE_CHARS + 1), False),
    ],
)
def test_invalid_edits_cannot_modify_game(store, ply, text, starred):
    game_id = import_pgn(store, SOURCE)["ids"][0]
    before = store.get(game_id)
    with pytest.raises(ValueError):
        save_note(store, game_id, 0, ply, text, starred)
    assert store.get(game_id) == before


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"0": None},
        {"0": {"text": "ok"}},
        {"1": {"text": "", "starred": False}},
        {"1": {"text": 42, "starred": True}},
        {"2": {"text": "ok", "starred": True, "cp": 12}},
        *({key: {"text": "ok", "starred": True}} for key in [1, "01", "-1", " 0", "٥", "5"]),
    ],
)
def test_external_records_need_a_canonical_position_and_entry(bad):
    game = dict(parse_pgn(SOURCE)[0], annotations=bad)
    with pytest.raises(ValueError):
        validate_notes(game)
    with pytest.raises(ValueError):
        export_pgn(game)


def test_total_size_uses_utf8_bytes(store, monkeypatch):
    monkeypatch.setattr(notes, "MAX_TOTAL_NOTE_BYTES", 5)
    game_id = import_pgn(store, SOURCE)["ids"][0]
    save_note(store, game_id, 0, 1, "♙", False)
    with pytest.raises(ValueError, match="per game"):
        save_note(store, game_id, 1, 2, "♟", True)
    assert list(store.get(game_id)["annotations"]) == ["1"]


@pytest.mark.parametrize("review", [None, REVIEW])
def test_notes_stay_at_each_position_without_fabricating_analysis(store, review):
    game_id = import_pgn(store, SOURCE)["ids"][0]
    save_note(store, game_id, 0, 0, "ركز على الوسط", False)
    save_note(store, game_id, 1, 1, "Échec? ♟\n} 1. c4 * { [%eval #2] [%clk 0:59:59]", True)
    save_note(store, game_id, 2, 3, "", True)
    save_note(store, game_id, 3, 4, "Mate on h4.", False)
    game = store.get(game_id)
    output = export_pgn(game, review)
    stream = StringIO(output)
    parsed = chess.pgn.read_game(stream)
    assert parsed and not parsed.errors and chess.pgn.read_game(stream) is None
    assert parse_pgn(output)[0]["moves"] == game["moves"]
    assert [m.uci() for m in parsed.mainline_moves()] == game["moves"]
    positions = [parsed, *parsed.mainline()]
    assert "Practice ركز على الوسط" in parsed.comment
    assert "Bookmarked. Échec? ♟ ) 1. c4 * ( [ %eval #2]" in positions[1].comment
    assert positions[1].clock() is None
    assert "Bookmarked." in positions[3].comment
    assert "Mate on h4." in positions[4].comment
    if review:
        assert positions[0].eval().white().score() == 10
        assert positions[1].eval().white().score() == -40
        assert positions[1].eval_depth() == 9
        assert "Engine preferred e4." in positions[1].comment
        assert positions[3].eval().white().mate() == -1
        assert positions[4].eval().white().mate() == 0
    else:
        assert all(p.eval() is None for p in positions)
        assert "Engine preferred" not in output


def test_positions_count_from_nonstandard_black_start(store):
    source = (
        '[SetUp "1"]\n[FEN "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"]\n'
        "\n7... dxe3 8. fxe3 *\n"
    )
    game_id = import_pgn(store, source)["ids"][0]
    save_note(store, game_id, 0, 1, "En passant", True)
    output = export_pgn(store.get(game_id))
    assert "7... dxe3 { Bookmarked. En passant } 8. fxe3 *" in output
