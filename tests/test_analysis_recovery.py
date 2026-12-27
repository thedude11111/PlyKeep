"""Disposable engine streams must not misattribute or replace saved reviews."""

import json
import sys
from contextlib import closing
from types import SimpleNamespace

import chess
import chess.engine
import pytest

from dgtledger import analysis
from dgtledger.notes import save_note
from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game

_SCRIPT = """
import json
import sys

searches = iter(json.loads(sys.argv[1]))
for raw in sys.stdin:
    command = raw.strip()
    if command == "uci":
        print("id name Offline fixture")
        print("option name MultiPV type spin default 1 min 1 max 2")
        print("uciok")
    elif command == "isready":
        print("readyok")
    elif command.startswith("go"):
        search = next(searches)
        for line in search["info"]:
            print(line)
        print("bestmove " + search["best"])
    elif command == "quit":
        break
"""


@pytest.fixture
def engine(monkeypatch):
    fixture = SimpleNamespace(searches=[], processes=[])
    real_open = chess.engine.UciProtocol.popen

    async def open_fixture(path, **kwargs):
        assert path == "offline-fixture"
        transport, protocol = await real_open(
            [sys.executable, "-I", "-u", "-c", _SCRIPT, json.dumps(fixture.searches)],
            **kwargs,
        )
        fixture.processes.append(transport)
        return transport, protocol

    monkeypatch.setattr(chess.engine.UciProtocol, "popen", staticmethod(open_fixture))
    yield fixture
    assert all(process.get_returncode() == 0 for process in fixture.processes)


def _search(best, *info):
    return {"best": best, "info": list(info)}


@pytest.mark.parametrize("explicit_primary", [False, True])
def test_secondary_lines_cannot_replace_mainline_scores_or_move_attribution(
    engine, explicit_primary
):
    primary = "multipv 1 " if explicit_primary else ""
    engine.searches = [
        _search(
            "e2e4",
            f"info depth 8 {primary}score cp 40 wdl 500 400 100 pv e2e4 e7e5",
            "info depth 8 multipv 2 score cp -400 wdl 0 100 900 pv d2d4 d7d5",
        ),
        _search(
            "e7e5",
            f"info depth 8 {primary}score cp -10 wdl 200 500 300 pv e7e5 g1f3",
            "info depth 8 multipv 2 score cp -300 wdl 0 100 900 pv c7c5 g1f3",
        ),
    ]
    before, after = analysis.analyse("offline-fixture", chess.STARTING_FEN, ["e2e4"])["positions"]
    assert (before["cp"], before["best"], before["line"]) == (40, "e2e4", ["e4", "e5"])
    assert (after["cp"], after["best"], after["line"]) == (10, "e7e5", ["e5", "Nf3"])
    assert (after["loss"], after["swing"]) == (30, 15.0)


def test_secondary_only_replacement_preserves_prior_review_and_user_notes(engine, tmp_path):
    engine.searches = [
        _search("e2e4", "info depth 8 score cp 40 pv e2e4"),
        _search("e7e5", "info depth 8 score cp -10 pv e7e5"),
    ]
    with closing(Store(tmp_path / "review.db")) as store:
        with store.transaction():
            game = store.insert(new_game(moves=["e2e4"], notes="Check the center"))
        save_note(store, game["id"], game["revision"], 1, "Compare both replies", True)
        with closing(Runtime(store, engine="offline-fixture")) as runtime:
            runtime.review(game["id"], 0.001)
            runtime.worker.join(timeout=10)
            assert not runtime.worker.is_alive() and runtime.job["state"] == "done"
            prior = store.analysis(game["id"])
            saved = store.get(game["id"])
            engine.searches = [
                _search("e2e4", "info depth 8 multipv 2 score cp -400 pv d2d4"),
                _search("e7e5", "info depth 8 multipv 2 score cp -300 pv c7c5"),
            ]
            runtime.review(game["id"], 0.001)
            runtime.worker.join(timeout=10)
            assert not runtime.worker.is_alive()
            assert runtime.job["state"] == "error"
            assert store.analysis(game["id"]) == prior
            assert store.get(game["id"]) == saved
