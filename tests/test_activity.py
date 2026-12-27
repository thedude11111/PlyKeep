"""Activity pages over disposable SQLite journals, without opening any ports."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from dgtledger.activity import recent_events
from dgtledger.store import Store


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "é # activity.db")) as db:
        yield db


def test_moves_survive_a_day_of_idle_requests(store):
    with store.transaction():
        store.event("move", 1, san="d4")
        store.event("move", 1, san="Nf6")
        store.event("finished", 1, result="1/2-1/2")
        for n in range(32_000):
            store.event("sent", now=3 * n, hex="42")
    first = recent_events(store, limit=2)
    assert [row["kind"] for row in first] == ["finished", "move"]
    assert first[1]["detail"] == {"san": "Nf6"}
    assert [e["id"] for e in recent_events(store, before=first[-1]["id"])] == [1]
    assert recent_events(store, routine=True) == store.events(limit=100)
    assert store.counts()["events"] == 32_003


def test_only_position_requests_are_hidden(store):
    with store.transaction():
        store.chunk(b"abc", None, 1)
        store.event("sent", hex="42")
        store.event("received", hex="42")
        store.event("sent", hex="44")
        store.event("sent", hex="4d")
        store.event("sent", hex=42)
        store.event("sent", hex="4200")
        store.event("sent", message="unrecognised")
        store.event("sent", hex=None)
        store.event("sent", hex="42", note="routine")
    raw = store.events()
    assert recent_events(store) == raw[1:-1]
    assert recent_events(store, routine=True) == raw


def test_game_cursor_ignores_other_games_and_new_writes(store):
    with store.transaction():
        store.event("move", 1, now=10, san="e4")
        store.event("move", 2, now=9, san="d4")
        store.event("sent", 1, now=8, hex="42")
        store.event("move", 1, now=7, san="e5")
        store.event("connection", now=7)
    (last,) = recent_events(store, game_id=1, limit=1)
    assert last["detail"]["san"] == "e5"
    with store.transaction():
        store.event("move", 1, san="Nf3")
    older = recent_events(store, game_id=1, before=last["id"])
    assert [e["detail"]["san"] for e in older] == ["e4"]
    assert recent_events(store, before=older[-1]["id"]) == []
    assert recent_events(store, game_id=1, routine=True) == store.events(1)
    assert recent_events(store, game_id=3) == []


def test_reader_does_not_wait_for_pending_recorder_transaction(store):
    with store.transaction():
        store.event("ready")
    with ThreadPoolExecutor(max_workers=1) as pool, store.transaction():
        store.event("started", 1)
        prior = pool.submit(recent_events, store).result(timeout=3)
        assert [row["kind"] for row in prior] == ["ready"]
    assert recent_events(store) == store.events()


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 501},
        {"limit": True},
        {"before": 0},
        {"before": 2**63},
        {"before": 1.5},
        {"game_id": -1},
        {"game_id": 2**63},
        {"game_id": "1"},
        {"routine": 1},
    ],
)
def test_invalid_filters(store, options):
    with pytest.raises(ValueError):
        recent_events(store, **options)
