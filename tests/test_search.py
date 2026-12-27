"""Archive search works beyond the displayed page and leaves capture alone."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import chess
import pytest

from dgtledger.reconcile import cells_for
from dgtledger.search import rows_for
from dgtledger.store import Store, new_game


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "Games Ω #1" / "100% local.db")) as st:
        yield st


def ids(store, **options):
    return [row["id"] for row in rows_for(store, **options)]


def test_search_before_pagination_with_new_arrivals(store):
    with store.transaction():
        for i in range(1, 250):
            source = "bridge" if i in {1, 4, 76, 135} else "board"
            store.insert(new_game(source, white="Alice" if i < 130 else "Robin", moves=["d2d4"]))
    assert ids(store) == list(range(249, 149, -1))
    query = {"query": "Alice", "by": "bridge", "limit": 2}
    page = ids(store, **query)
    assert page == [76, 4]
    with store.transaction():
        store.insert(new_game("bridge", white="Alice", moves=["d2d4"]))
    assert ids(store, before=page[-1], **query) == [1]
    assert ids(store, before=1, **query) == []
    assert ids(store, **query) == [250, 76]
    assert ids(store, query=" Alice  ", before=100, limit=1) == [99]


def test_matching_and_summary_privacy(store):
    with store.transaction():
        g = store.insert(
            new_game(
                "bridge",
                white="Straße",
                black="Zoë",
                event="Κύπελλο",
                date="2026.03.28",
                moves=["e2e4", "c7c5"],
                notes="Severe time pressure 20%_off",
                annotations={"1": {"text": "Central initiative", "starred": True}},
                original="OriginalGameMarker",
                result="1/2-1/2",
            )
        )
        store.put_analysis(g["id"], {"private": "PrivateEngineMarker"})
    for text in (
        "strasse",
        "Zoe\u0308",
        "  Straße Zoë   ",
        "ΚΎΠΕΛΛΟ",
        "2026-03-28",
        "2026.03",
        "20%_off",
        "PRESSURE",
        "central initi",
        "bridge",
        "wireless",
        "1/2-1/2",
        "½–½",
        "sicilian",
        "B20",
    ):
        assert ids(store, query=text, by="analysed") == [g["id"]], text
    for text in ("OriginalGameMarker", "PrivateEngineMarker", "20A_off", "' OR 1=1 --"):
        assert ids(store, query=text) == []
    card = rows_for(store, query="PRESSURE")[0]
    board = chess.Board()
    board.push_san("e4")
    board.push_san("c5")
    assert card == {
        **store.listing()[0],
        "termination": None,
        "cells": cells_for(board),
        "opening": "B20 · Sicilian Defense",
    }


def test_lookups_use_current_moves_and_hide_live_openings(store):
    with store.transaction():
        store.insert(new_game(moves=["e2e4", "c7c5"]))
        live = store.insert(new_game(moves=["e2e4", "c7c5"]), live=True)
    (archived,) = rows_for(store, query="sicilian")
    live_card = rows_for(store)[0]
    assert archived["id"] == 1
    assert live_card["live"] and live_card["opening"] == ""
    assert live_card["cells"] == archived["cells"]
    with store.transaction():
        live.update(live=False, moves=["e2e4", "e7e5", "g1f3", "b8c6", "f1b5"], notes="Castle")
        store.save(live)
    updated = rows_for(store, query="castle")[0]
    assert updated["id"] == live_card["id"]
    assert updated["cells"] != live_card["cells"]
    assert updated["revision"] == live_card["revision"] + 1
    assert updated["opening"] == "C60 · Ruy Lopez"
    assert ids(store, query="C60") == [live["id"]]


def test_draft_preview_and_filter(store):
    board = chess.Board()
    board.push_san("e4")
    board.push_san("c5")
    draft = {"cells": cells_for(board), "paths": [{"moves": ["e2e4", "c7c5"]}]}
    with store.transaction():
        store.insert(new_game(date="????.??.??", flags=["Unconfirmed"], draft=draft))
        store.insert(new_game("import", moves=["e2e4", "c7c5"]))
    (card,) = rows_for(store, by="flagged", query="Undated")
    assert card["draft"] is True and card["cells"] == draft["cells"]
    assert card["opening"] == "" and card["plies"] == 0
    assert ids(store, by="board", query="Sicilian") == []
    assert ids(store, by="import", query="sicilian") == [2]


def test_reset_is_an_ending_reason_independent_of_score_quality_or_result(store):
    moves = ["e2e4", "e7e5"]
    reset = {"moves": moves, "termination": "pieces reset"}
    with store.transaction():
        store.insert(new_game("bridge", **reset))
        store.insert(new_game(**reset, flags=["Finished with an unresolved position"]))
        store.insert(new_game(**reset, result="1/2-1/2"))  # User entered the result later.
        store.insert(new_game(moves=moves, termination="manual"))
        store.insert(new_game(moves=moves, result="1-0", termination="king gesture"))
        store.insert(new_game(moves=moves), live=True)
    assert ids(store) == [6, 5, 4, 3, 2, 1]
    assert ids(store, by="reset", limit=2) == [3, 2]
    assert ids(store, by="reset", before=2) == [1]
    assert ids(store, by="completed") == [5, 3]
    assert ids(store, by="flagged") == [2]
    assert ids(store, by="bridge", query="board reset") == [1]
    assert ids(store, query="no result") == [2, 1]
    cards = rows_for(store, by="reset")
    assert all(card["termination"] == "pieces reset" for card in cards)
    assert cards[1]["flags"] == ["Finished with an unresolved position"]
    assert cards[2]["result"] == "*" and not cards[2]["flags"]


def test_completed_requires_confirmed_play_and_a_result(store):
    line = {"moves": ["d2d4"], "result": "1-0"}
    with store.transaction():
        store.insert(new_game("import", **line))
        store.insert(new_game("sample", **line))
        store.insert(new_game(result="1-0"))
        store.insert(new_game(**line, flags=["Gap in sensor data"]))
        store.insert(new_game(**line, draft={"cells": cells_for(chess.Board())}))
        store.insert(new_game(**line), live=True)
    assert ids(store, by="completed") == [1]
    assert ids(store, by="flagged") == [5, 4]
    assert ids(store, by="sample") == [2]


def test_same_piece_layout_with_different_en_passant_rights(store):
    # In the first line, Black can capture en passant on e3. The board
    # thumbnails are identical but the ECO and opening name must differ.
    with store.transaction():
        for line in ("Nc3 e5 f4 exf4 e4", "e4 e5 f4 exf4 Nc3"):
            board = chess.Board()
            moves = [board.push_san(text).uci() for text in line.split()]
            store.insert(new_game(moves=moves))
    first, second = rows_for(store)
    assert first["cells"] == second["cells"]
    assert ids(store, query="A00") == [1]
    assert ids(store, query="Mason-Keres") == [2]


def test_custom_start_is_part_of_the_card_cache_key(store):
    custom = chess.Board()
    custom.remove_piece_at(chess.H2)
    with store.transaction():
        store.insert(new_game(moves=["e2e4", "c7c5"]))
        store.insert(new_game(start_fen=custom.fen(), moves=["e2e4", "c7c5"]))
    special, normal = rows_for(store)
    assert special["cells"] != normal["cells"]
    assert special["opening"] == ""
    assert ids(store, query="B20") == [1]


def test_reader_uses_a_committed_snapshot_without_recorder_lock(store):
    with store.transaction():
        store.insert(new_game(moves=["e2e4"]))
    with ThreadPoolExecutor(max_workers=1) as pool, store.transaction():
        store.insert(new_game(moves=["d2d4"]))
        assert pool.submit(ids, store).result(timeout=3) == [1]
    assert ids(store) == [2, 1]


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 501},
        {"before": 0},
        {"before": 2**63},
        {"query": "x" * 121},
        {"by": "other"},
    ],
)
def test_invalid_filters(store, options):
    with pytest.raises(ValueError):
        rows_for(store, **options)
