"""Export disposable club archives while recording continues."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import StringIO
from threading import Event

import chess.pgn
import pytest

from dgtledger import batch
from dgtledger.batch import export_games
from dgtledger.library import corrected_copy, example, import_pgn
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.notes import save_note
from dgtledger.store import Store, new_game


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "Games Ω #1" / "100% local.db")) as ledger:
        yield ledger


def test_mixed_library_yields_current_scores_in_id_order_without_analysis(store):
    with store.transaction():
        first = store.insert(
            new_game(
                white="José", black="ليلى", moves=["f2f3", "e7e5", "g2g4", "d8h4"], result="0-1"
            )
        )
        store.put_analysis(first["id"], {"engine": "Hidden engine", "positions": []})
        store.insert(new_game("bridge", moves=["c2c4"], draft={"paths": []}))
        wireless = store.insert(new_game("bridge", moves=["d2d4"], notes="Private note"))
        store.insert(new_game())
        store.insert(new_game(moves=["e2e4"]), live=True)
    save_note(store, first["id"], 0, 3, "Consider the threat", True)
    example(store)
    pgn = (
        '[SetUp "1"]\n[FEN "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 7"]\n'
        "\n7... dxe3 {[%eval 0.5]} 8. fxe3 *\n\n"
    )
    a, b = import_pgn(store, pgn * 2)["ids"]
    copy = corrected_copy(store, a, 0, ["dxe3", "dxe3"], "*")
    before = store.counts(), store.active(), store.setting("library_revision")

    text, included, omitted = export_games(store)
    assert (included, omitted) == (5, 4)
    assert "Hidden engine" not in text and "[%eval" not in text
    assert "Private note" in text and "Bookmarked. Consider the threat" in text
    expected = [store.get(key) for key in (first["id"], wireless["id"], a, b, copy)]
    assert text == "".join(export_pgn(game) for game in expected)
    assert [g["moves"] for g in parse_pgn(text)] == [g["moves"] for g in expected]
    handle = StringIO(text)
    for game in expected:
        parsed = chess.pgn.read_game(handle)
        assert parsed and not parsed.errors
        assert [m.uci() for m in parsed.mainline_moves()] == game["moves"]
        assert parsed.headers["Result"] == game["result"]
        assert parsed.headers["White"] == game["white"]
        assert parsed.headers["Black"] == game["black"]
    assert chess.pgn.read_game(handle) is None
    assert before == (store.counts(), store.active(), store.setting("library_revision"))


def test_played_date_is_exact_and_limits_both_counts(store):
    assert export_games(store) == ("", 0, 0)
    with store.transaction():
        for value in ("2024-02-29", "2024.02.29", "2024.02.??", "????.??.??", "2024.03.01"):
            store.insert(new_game(date=value, moves=["e2e4"]))
        store.insert(new_game(date="2024.02.29", moves=["e2e4"]), live=True)
        store.insert(new_game(date="2024.03.02", moves=["e2e4"], draft={"paths": []}))
    assert export_games(store)[1:] == (5, 2)
    text, included, omitted = export_games(store, "2024.02.29")
    assert (included, omitted) == (2, 1)
    assert [g["date"] for g in parse_pgn(text)] == ["2024.02.29", "2024.02.29"]
    assert export_games(store, "2024.03.02") == ("", 0, 1)
    assert export_games(store, "2024.03.03") == ("", 0, 0)


@pytest.mark.parametrize(
    "date", ["", 20240229, "????.??.??", "20240229", "2024-02-29", "2024.2.29", "2026.02.29"]
)
def test_date_cannot_broaden_the_export(store, date):
    with pytest.raises(ValueError, match="date"):
        export_games(store, date)


def test_writer_can_edit_later_rows_without_changing_in_progress_export(store, monkeypatch):
    with store.transaction():
        for name in ["A", "B", "C"]:
            last = store.insert(new_game(white=name, moves=["e2e4"]))
    reached, resume = Event(), Event()

    def pause_at_first(game):
        if game["white"] == "A":
            reached.set()
            assert resume.wait(5)
        return export_pgn(game)

    monkeypatch.setattr(batch, "export_pgn", pause_at_first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(export_games, store)
        try:
            assert reached.wait(5)
            with store.transaction():
                last["white"] = "Edited"
                store.save(last)
                store.insert(new_game(moves=["d2d4"]), live=True)
        finally:
            resume.set()
        text, included, omitted = pending.result(timeout=5)
    assert (included, omitted) == (3, 0)
    assert [g["white"] for g in parse_pgn(text)] == ["A", "B", "C"]
    later, included, omitted = export_games(store)
    assert (included, omitted) == (3, 1)
    assert parse_pgn(later)[-1]["white"] == "Edited"


def test_reject_invalid_second_score_instead_of_silent_omission(store):
    with store.transaction():
        store.insert(new_game(moves=["e2e4"]))
        store.insert(new_game(moves=["e2e5"]))
    with pytest.raises(ValueError, match="game 2"):
        export_games(store)


def test_long_score_reports_the_specific_game(store, monkeypatch):
    import_pgn(store, "1. e4 *\n\n1. d4 d5 *")
    monkeypatch.setattr(batch, "MAX_PLIES", 1)
    with pytest.raises(ValueError, match="Game 2 exceeds"):
        export_games(store)


@pytest.mark.parametrize("limit", ["MAX_GAMES", "MAX_TOTAL_PLIES", "MAX_PGN_BYTES"])
def test_limits_are_inclusive_and_utf8_counts_bytes(store, monkeypatch, limit):
    with store.transaction():
        store.insert(new_game(white="中", moves=["e2e4"]))
        store.insert(new_game(white="ليلى", moves=["d2d4", "d7d5"]))
    text, _, _ = export_games(store)
    threshold = {"MAX_GAMES": 2, "MAX_TOTAL_PLIES": 3, "MAX_PGN_BYTES": len(text.encode())}[limit]
    monkeypatch.setattr(batch, limit, threshold)
    assert export_games(store) == (text, 2, 0)
    monkeypatch.setattr(batch, limit, threshold - 1)
    with pytest.raises(ValueError, match="single date"):
        export_games(store)
