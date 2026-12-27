"""Exercise the temporary variation search without a board or external engine."""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from threading import Event

import chess
import chess.engine
import pytest

from dgtledger import analysis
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


@pytest.fixture
def rt(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected engine process")

    monkeypatch.setattr(chess.engine.UciProtocol, "popen", unexpected)
    with closing(Store(tmp_path / "temporary.db")) as store:
        with store.transaction():
            store.insert(new_game(moves=["e2e4", "e7e5", "g1f3"]))
            store.put_analysis(1, {"engine": "Prior review", "positions": []})
        with closing(Runtime(store, engine="simulated")) as runtime:
            yield runtime


# Keep the real parser, subprocess and event loop. This isolated process expects
# exactly one search and fails if it receives a prefix or discards the history.
OPEN = chess.engine.UciProtocol.popen


def test_selected_fork_only_over_uci_and_no_mutation(rt, monkeypatch):
    script = """
import sys
for raw in sys.stdin:
    line = raw.strip()
    if line == "uci":
        print("id name Fixture")
        print("uciok")
    elif line == "isready":
        print("readyok")
    elif line.startswith("position"):
        assert line == "position startpos moves e2e4 c7c5 g1f3"
        history = line
    elif line.startswith("go"):
        assert history and line == "go movetime 300"
        history = None
        print("info depth 11 score cp -30 wdl 100 500 400 pv d7d6 d2d4")
        print("bestmove d7d6")
    elif line == "quit":
        break
"""
    processes = []

    async def open_fixture(path, **kwargs):
        assert path == "simulated"
        transport, protocol = await OPEN([sys.executable, "-I", "-u", "-c", script], **kwargs)
        processes.append(transport)
        return transport, protocol

    monkeypatch.setattr(chess.engine.UciProtocol, "popen", staticmethod(open_fixture))
    changes = rt.store.db.total_changes
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(rt.evaluate, 1, 1, ["c7c5", "g1f3"], 0).result(timeout=15)
    assert len(processes) == 1 and processes[0].get_returncode() == 0
    assert result["engine"] == "Fixture" and result["seconds"] == 0.3
    p = result["position"]
    assert (p["ply"], p["depth"], p["cp"], p["wdl"]) == (3, 11, 30, [400, 500, 100])
    assert p["best"] == "d7d6" and p["line"] == ["d6", "d4"]
    assert p["loss"] is None and p["swing"] is None
    assert rt.store.db.total_changes == changes and rt.job is None
    assert rt.store.analysis(1)["engine"] == "Prior review"
    assert not rt.status()["evaluating"]


def test_terminal_fork_preserves_repetitions_and_needs_no_process(rt):
    cycle = ["g1f3", "g8f6", "f3g1", "f6g8"]
    with rt.store.transaction():
        rt.store.insert(new_game(moves=cycle * 3))
    draw = rt.evaluate(2, 12, cycle)
    assert draw["position"]["result"] == "1/2-1/2" and draw["position"]["ply"] == 16
    mate = rt.evaluate(1, 0, ["f2f3", "e7e5", "g2g4", "d8h4"])
    assert mate["position"]["mate"] == 0 and mate["position"]["result"] == "0-1"
    assert mate["seconds"] == 0


@pytest.mark.parametrize(
    ("ply", "moves", "revision"),
    [
        (-1, [], 0),
        (True, [], 0),
        (4, [], 0),
        (1, ["e7e5"], 1),
        (1, [], False),
        (1, ["e7e5"] * 33, 0),
        (1, ["e7e4"], 0),
        (1, ["0000"], 0),
        (1, "d7d5", 0),
        (0, ["f2f3", "e7e5", "g2g4", "d8h4", "e2e4"], 0),
    ],
)
def test_invalid_or_stale_input_does_not_launch(rt, ply, moves, revision):
    with pytest.raises(ValueError):
        rt.evaluate(1, ply, moves, revision)
    assert not rt.status()["evaluating"]


def test_unconfirmed_unavailable_and_failed_recorders(rt):
    with pytest.raises(LookupError):
        rt.evaluate(2**63, 0, [])
    with rt.store.transaction():
        rt.store.insert(new_game(moves=["e2e4"], draft={"paths": []}))
    with pytest.raises(ValueError):
        rt.evaluate(2, 0, [])
    rt.engine = None
    with pytest.raises(ValueError):
        rt.evaluate(1, 0, [])
    rt.engine = "simulated"
    rt.rec.source_error = "Write failed"
    with pytest.raises(ValueError):
        rt.evaluate(1, 0, [])
    rt.rec.source_error = None
    rt.failure = "Recorder stopped"
    with pytest.raises(ValueError):
        rt.evaluate(1, 0, [])
    rt.failure = None
    rt.rec.status("connected", "Fixture", now=0)
    rt.rec.feed(START, now=1)
    rt.rec.feed(E4[:5], now=2)  # Piece in hand, no game row yet.
    with pytest.raises(ValueError):
        rt.evaluate(1, 0, [])


@pytest.fixture
def paused(rt, monkeypatch):
    entered, release = Event(), Event()

    def hold(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=8)
        return {"position": {"cp": 100}, "positions": []}

    monkeypatch.setattr("dgtledger.runtime.evaluate_position", hold)
    monkeypatch.setattr("dgtledger.runtime.analyse", hold)
    try:
        yield entered, release
    finally:
        release.set()


def test_recorder_commits_while_search_is_paused_and_discards_score(rt, paused):
    entered, release = paused
    rt.rec.status("connected", "Fixture", now=0)
    rt.rec.feed(START, now=1)

    def record():
        rt.rec.feed(E4, now=2)
        rt.rec.tick(now=3)
        return rt.store.active()["moves"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        search = pool.submit(rt.evaluate, 1, 1, ["c7c5"])
        assert entered.wait(timeout=3)
        try:
            assert pool.submit(record).result(timeout=3) == ["e2e4"]
            assert rt.status()["blocked"] and rt.status()["evaluating"]
        finally:
            release.set()
        with pytest.raises(ValueError, match="cancelled"):
            search.result(timeout=3)
    assert rt.store.analysis(1)["engine"] == "Prior review"
    assert not rt.status()["evaluating"]


@pytest.mark.parametrize("action", ["edit", "disconnect", "lost", "cancel", "stop", "failure"])
def test_discard_changed_result_and_exclude_competing_requests(rt, paused, action):
    entered, release = paused
    with ThreadPoolExecutor(max_workers=1) as pool:
        search = pool.submit(rt.evaluate, 1, 1, [])
        assert entered.wait(timeout=3)
        try:
            if action == "edit":
                with rt.store.transaction():
                    game = rt.store.get(1)
                    game["notes"] = "A later edit"
                    rt.store.save(game)
            elif action == "disconnect":
                rt.disconnect()
            elif action == "lost":
                rt.rec.status("disconnected", "USB lost", now=0)
            elif action == "cancel":
                rt.cancel.set()
            elif action == "stop":
                rt.stopping.set()
            else:
                rt.rec.source_error = "Cannot write"
            with pytest.raises(ValueError, match="already running"):
                rt.review(1, 0.15)
            with pytest.raises(ValueError, match="already running"):
                rt.evaluate(1, 0, [])
        finally:
            release.set()
        with pytest.raises(ValueError, match="changed|cancelled"):
            search.result(timeout=3)
    assert not rt.status()["evaluating"] and rt.job is None


def test_idle_polls_do_not_cancel_a_position_search(rt, paused):
    entered, release = paused
    rt.rec.status("connected", "Fixture", now=0)
    rt.rec.feed(START, now=1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        search = pool.submit(rt.evaluate, 1, 1, [])
        assert entered.wait(timeout=3)
        try:
            rt.rec.sent(b"\x42")
            assert rt.rec.feed(START, now=4)
        finally:
            release.set()
        assert search.result(timeout=3)["position"]["cp"] == 100


def test_shutdown_waits_for_search_and_prevents_reentry(rt, paused):
    entered, release = paused
    with ThreadPoolExecutor(max_workers=2) as pool:
        search = pool.submit(rt.evaluate, 1, 1, [])
        assert entered.wait(timeout=3)
        try:
            shutdown = pool.submit(rt.close)
            assert rt.stopping.wait(timeout=3)
            assert not shutdown.done()
        finally:
            release.set()
        with pytest.raises(ValueError, match="cancelled"):
            search.result(timeout=3)
        shutdown.result(timeout=3)
    with pytest.raises(ValueError, match="ready"):
        rt.evaluate(1, 1, [])


def test_whole_game_worker_also_excludes_position_search(rt, paused):
    entered, release = paused
    rt.review(1, 0.15)
    assert entered.wait(timeout=3)
    rt.cancel.set()
    with pytest.raises(ValueError, match="already running"):
        rt.evaluate(1, 1, [])
    release.set()
    rt.worker.join(timeout=3)
    assert rt.job["state"] == "cancelled"


def test_recheck_after_validation_and_initialization(rt, monkeypatch):
    original = analysis._validate

    def validate(*args):
        rt.cancel.set()
        return original(*args)

    monkeypatch.setattr(analysis, "_validate", validate)
    with pytest.raises(ValueError, match="cancelled"):
        rt.evaluate(1, 1, [])
    monkeypatch.setattr(analysis, "_validate", original)

    @asynccontextmanager
    async def delayed_init(path):
        rt.cancel.set()
        yield None  # Must not attempt a search.

    monkeypatch.setattr(analysis, "_session", delayed_init)
    with pytest.raises(ValueError, match="cancelled"):
        rt.evaluate(1, 1, [])


def test_engine_failure_releases_the_slot_and_hides_paths(rt, monkeypatch):
    async def missing(*args, **kwargs):
        raise FileNotFoundError("private installation path")

    monkeypatch.setattr(chess.engine.UciProtocol, "popen", missing)
    with pytest.raises(ValueError, match="local engine") as error:
        rt.evaluate(1, 1, [])
    assert "private" not in str(error.value) and not rt.status()["evaluating"]
