"""Real journal and HTTP requests with an engine paused between positions."""

from contextlib import closing
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient

from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game
from dgtledger.web import create_app


class Engine:
    def __init__(self):
        self.calls = []
        self.entered = [Event() for _ in range(3)]
        self.release = [Event() for _ in range(3)]
        self.fail = False

    def __call__(self, path, fen, moves, *, seconds, progress):
        index = len(self.calls)
        self.calls.append((moves[0], seconds))
        progress(1, len(moves) + 1)
        self.entered[index].set()
        if not self.release[index].wait(timeout=8):
            raise TimeoutError("Test engine was never released")
        if self.fail:
            raise OSError("sensitive path")
        # Deliberately omit a callback after release. The worker must still
        # recheck cancellation, recording status and the score at commit.
        return {"engine": "Fixture", "seconds": seconds, "positions": [{}] * (len(moves) + 1)}


@pytest.fixture
def service(tmp_path, monkeypatch):
    engine = Engine()
    monkeypatch.setattr("dgtledger.runtime.analyse", engine)
    with closing(Store(tmp_path / "review.db")) as store:
        with store.transaction():
            store.insert(new_game("board", moves=["e2e4"]))
            store.insert(new_game("bridge", moves=["c2c4", "e7e5"]))
            store.insert(new_game("import", moves=["d2d4", "d7d5", "c2c4"]))
        rt = Runtime(store, engine="test-engine")
        with TestClient(
            create_app(rt), base_url="http://127.0.0.1:8765", headers={"X-Ledger": "1"}
        ) as client:
            cards = client.get("/api/games").json()
            refs = [{k: card[k] for k in ("id", "uid", "revision")} for card in cards]
            try:
                yield client, rt, engine, refs
            finally:
                for event in engine.release:
                    event.set()


def start(client, refs):
    response = client.post("/api/review-games", json={"games": refs})
    assert response.status_code == 200, response.text
    return response.json()


def finish(rt):
    rt.worker.join(timeout=5)
    assert not rt.worker.is_alive()
    return rt.status()["job"]


def test_quick_review_follows_selection_and_persists_separately(service, monkeypatch):
    client, rt, engine, refs = service
    # Five plies exercise the exact budget with a scaled-down limit.
    monkeypatch.setattr("dgtledger.runtime.MAX_REVIEW_PLIES", 5)
    selected = [refs[1], refs[0]]
    job = start(client, selected)
    assert job == {
        "id": 2,
        "state": "running",
        "total": 3,
        "done": 0,
        "batch": True,
        "count": 2,
        "completed": 0,
        "token": job["token"],
    }
    assert job["token"] and engine.entered[0].wait(3)
    assert client.get("/api/state").json()["job"] == {**job, "done": 1}
    engine.release[0].set()
    assert engine.entered[1].wait(3)
    current = {**job, "id": 3, "total": 4, "completed": 1}
    assert client.get("/api/state").json()["job"] == {**current, "done": 1}
    assert rt.store.analysis(2) and not rt.store.analysis(3)
    engine.release[1].set()
    assert finish(rt) == {**current, "state": "done", "done": 4, "completed": 2}
    assert engine.calls == [("c2c4", 0.15), ("d2d4", 0.15)]
    assert not rt.store.analysis(1)
    assert [row["game_id"] for row in rt.store.events()] == [3, 2]
    assert all(row["revision"] == 0 for row in rt.store.listing())
    assert client.post("/api/review-games", json={"games": selected}).status_code == 400
    assert len(engine.calls) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "empty",
        "duplicate",
        "too many",
        "too long",
        "unknown",
        "uid",
        "stale",
        "sample",
        "zero",
        "flags",
        "draft",
        "live",
        "analysed",
        "missing engine",
    ],
)
def test_entire_selection_must_qualify_before_starting(service, bad, monkeypatch):
    client, rt, engine, refs = service
    if bad == "empty":
        refs = []
    elif bad == "duplicate":
        refs.append(refs[0])
    elif bad == "too many":
        refs = refs * 5
    elif bad == "too long":
        monkeypatch.setattr("dgtledger.runtime.MAX_REVIEW_PLIES", 5)
    elif bad == "unknown":
        refs[-1]["id"] = 99
    elif bad == "uid":
        refs[-1]["uid"] = refs[0]["uid"]
    elif bad == "stale":
        refs[-1]["revision"] += 1
    elif bad == "missing engine":
        rt.engine = None
    elif bad == "analysed":
        with rt.store.transaction():
            rt.store.put_analysis(1, {"engine": "Previous review"})
    else:
        changes = {
            "sample": {"source": "sample"},
            "zero": {"moves": []},
            "flags": {"flags": ["gap"]},
            "draft": {"draft": {"cells": "." * 64}},
            "live": {"live": True},
        }
        with rt.store.transaction():
            game = rt.store.get(1)
            game.update(changes[bad])
            rt.store.save(game)
            refs[-1]["revision"] = game["revision"]
    response = client.post("/api/review-games", json={"games": refs})
    assert response.status_code == {"empty": 422, "too many": 422, "unknown": 404}.get(bad, 400)
    if bad in {"uid", "stale"}:
        assert "select games again" in response.json()["detail"]
    assert not engine.calls and rt.job is None and rt.worker is None


def test_worker_start_failure_does_not_leave_a_phantom_job(service, monkeypatch):
    _, rt, engine, refs = service

    def unavailable(thread):
        raise RuntimeError("cannot start thread")

    with monkeypatch.context() as patch:
        patch.setattr(Thread, "start", unavailable)
        with pytest.raises(ValueError, match="worker"):
            rt.review_games(refs)
    assert not engine.calls and rt.job is None and rt.worker is None


def opening(rt):
    start = (
        b"\x86\x00\x43"
        + bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
        + b"\x07" * 8
        + b"\x00" * 32
        + b"\x01" * 8
        + bytes.fromhex("02 03 04 06 05 04 03 02")
    )
    with rt.store.lock:
        rt.rec.status("connected", "Fixture", now=0)
        rt.rec.feed(start, now=1)
        rt.rec.feed(bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01"), now=2)
        rt.rec.tick(now=3)
    assert rt.store.active()["moves"] == ["e2e4"]


@pytest.mark.parametrize(
    "stop", ["cancel", "stop", "play", "play-then-finish", "edited", "later", "reviewed", "error"]
)
def test_keep_completed_reviews_and_discard_partial_or_stale_work(service, stop):
    client, rt, engine, refs = service
    engine.release[0].set()
    job = start(client, refs)
    assert engine.entered[1].wait(3)
    if stop == "cancel":
        assert client.post("/api/cancel", json={"token": job["token"]}).is_success
    elif stop == "stop":
        rt.stopping.set()
    elif stop.startswith("play"):
        opening(rt)
        if stop == "play-then-finish":
            active = rt.store.active()
            rt.rec.finish(active["id"], "*", active["revision"])
            assert not rt.blocked
    elif stop in {"edited", "later"}:
        with rt.store.transaction():
            game = rt.store.get(1 if stop == "later" else 2)
            game["notes"] = "Edited while Stockfish was busy"
            rt.store.save(game)
    elif stop == "reviewed":
        with rt.store.transaction():
            rt.store.put_analysis(2, {"engine": "Independent result"})
    elif stop == "error":
        engine.fail = True
    engine.release[1].set()
    final = finish(rt)
    assert final["completed"] == (2 if stop == "later" else 1)
    assert final["state"] == ("error" if stop == "error" else "cancelled")
    assert "sensitive path" not in str(final)
    assert rt.store.analysis(3)["engine"] == "Fixture"
    if stop == "reviewed":
        assert rt.store.analysis(2) == {"engine": "Independent result"}
    elif stop != "later":
        assert rt.store.analysis(2) is None
    assert not rt.store.analysis(1) and len(engine.calls) == 2


def test_stale_cancel_and_competing_requests_cannot_claim_the_active_slot(service):
    client, rt, engine, refs = service
    engine.release[0].set()
    previous = start(client, refs[:1])
    assert finish(rt)["state"] == "done"
    job = start(client, refs[1:])
    assert engine.entered[1].wait(3)
    assert job["token"] != previous["token"]
    assert client.post("/api/cancel", json={"token": previous["token"]}).status_code == 400
    assert not rt.cancel.is_set()
    assert client.post("/api/cancel", json={}).is_success
    assert client.post("/api/review-games", json={"games": refs[1:]}).status_code == 400
    assert client.post("/api/games/1/analyse", json={}).status_code == 400
    with pytest.raises(ValueError, match="already running"):
        rt.evaluate(1, 0, [])
    assert rt.cancel.is_set()
    engine.release[1].set()
    assert finish(rt)["state"] == "cancelled"
    assert not rt.store.analysis(2)
    # The original route can still replace an existing analysis deliberately.
    engine.release[2].set()
    single = client.post("/api/games/3/analyse", json={"preset": "deep"}).json()
    assert not single.get("batch") and single["token"] != job["token"]
    assert finish(rt)["state"] == "done"
    assert rt.store.analysis(3)["seconds"] == 0.6
