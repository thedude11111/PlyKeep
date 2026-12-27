"""A whole game can pass between two engine updates, including during shutdown."""

from contextlib import closing, contextmanager
from threading import Event

import pytest

from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game

START = (
    b"\x86\x00\x43"
    + bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
    + b"\x07" * 8
    + b"\x00" * 32
    + b"\x01" * 8
    + bytes.fromhex("02 03 04 06 05 04 03 02")
)
E4 = bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01")


@pytest.mark.parametrize("during_shutdown", [False, True])
def test_brief_game_stops_replacement_but_reset_allows_retry(
    tmp_path, monkeypatch, during_shutdown
):
    entered, release = Event(), Event()

    def analyse(path, fen, moves, *, seconds, progress):
        progress(1, 2)
        if during_shutdown:
            progress(2, 2)
        entered.set()
        if not release.wait(timeout=5):
            raise TimeoutError("Test did not release review")
        if not during_shutdown:
            progress(2, 2)
        return {"engine": "Replacement", "positions": [{"cp": 25}, {"cp": 20}]}

    monkeypatch.setattr("dgtledger.runtime.analyse", analyse)
    with (
        closing(Store(tmp_path / "review.db")) as store,
        closing(Runtime(store, engine="stub")) as rt,
    ):
        prior = {"engine": "Saved", "positions": [{"cp": 18}, {"cp": 11}]}
        with store.transaction():
            game = store.insert(new_game(moves=["d2d4"]))
            store.put_analysis(game["id"], prior)
        rt.rec.status("connected", "Synthetic board", now=0)
        rt.rec.feed(START, now=1)

        @contextmanager
        def paused_review():
            entered.clear()
            release.clear()
            job = rt.review(game["id"], 0.6)
            try:
                assert entered.wait(timeout=3)
                yield job
            finally:
                release.set()
                rt.worker.join(timeout=3)
                assert not rt.worker.is_alive()

        with paused_review() as first:
            rt.rec.feed(E4, now=2)
            rt.rec.tick(now=3)
            active = store.active()
            assert active["moves"] == ["e2e4"] and rt.blocked
            rt.rec.finish(active["id"], "*", active["revision"])
            assert not rt.blocked
        assert rt.status()["job"]["state"] == "cancelled"
        assert store.analysis(game["id"]) == prior
        assert not store.events(game["id"])

        # Setting the pieces back after finishing is not a new game.
        with paused_review() as retry:
            assert retry["token"] != first["token"]
            rt.rec.feed(START, now=4)
        assert rt.status()["job"]["state"] == "done"
        assert store.analysis(game["id"])["engine"] == "Replacement"
        assert [event["kind"] for event in store.events(game["id"])] == ["analysed"]
