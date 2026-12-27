"""Phone reviews use synthetic disposable scores and supplied local UCI lines only."""

import io
import json
from contextlib import closing

import chess
import chess.pgn
import pytest

from android.app.src.main.python import mobile
from dgtledger.store import new_game


@pytest.fixture
def ledger(tmp_path):
    with closing(mobile.Ledger(tmp_path / "phone.sqlite3")) as value:
        yield value


def call(ledger, mode, ident=0, **data):
    return json.loads(ledger.command(json.dumps(dict(op="review", mode=mode, id=ident, **data))))


def value(ledger, mode, ident=0, **data):
    result = call(ledger, mode, ident, **data)
    assert "error" not in result, result
    return result["value"]


def line(board, cp=30):
    best = next(iter(board.legal_moves)).uci()
    return f"info depth 8 seldepth 11 multipv 1 score cp {cp} wdl 400 300 300 nodes 15000 pv {best}"


def insert(ledger, **overrides):
    with ledger.store.transaction():
        return ledger.store.insert(new_game(moves=["e2e4", "e7e5"], **overrides))["id"]


def complete(ledger, ident=0):
    start = value(ledger, "start", ident)
    token = start["token"]
    total = start["total"]
    assert start["next"] == 0
    assert len(token) >= 24
    while True:
        run = ledger._review_run
        ply = len(run["positions"])
        result = value(ledger, "step", ident, token=token, ply=ply, info=line(run["board"]))
        if "report" in result:
            return result["report"]
        assert result == {"next": ply + 1, "total": total}


def test_example_terminal_is_synthesized_and_transient(ledger):
    before = ledger.store.counts()
    assert value(ledger, "load") == {"report": None}
    report = complete(ledger)
    assert report["engine"] == "Stockfish.js 19 Lite"
    assert len(report["positions"]) == 8
    last = report["positions"][-1]
    assert last == {
        "ply": 7,
        "cp": None,
        "mate": 0,
        "depth": None,
        "best": None,
        "line": [],
        "loss": None,
        "result": "1-0",
        "wdl": [1000, 0, 0],
        "swing": 0.0,
    }
    assert report["positions"][1]["cp"] == -30
    assert report["positions"][1]["wdl"] == [300, 300, 400]
    assert report["positions"][1]["loss"] == 60
    assert report["positions"][1]["swing"] == 10
    assert value(ledger, "load") == {"report": report}
    assert ledger.store.counts() == before


def test_saved_report_survives_reopen_and_preserves_score(ledger):
    ident = insert(ledger)
    before = ledger.store.get(ident)
    report = complete(ledger, ident)
    after = ledger.store.get(ident)
    assert after == dict(before, analysed=True)
    assert value(ledger, "load", ident) == {"report": report}
    with closing(mobile.Ledger(ledger.store.path)) as reopened:
        assert value(reopened, "load", ident) == {"report": report}
        assert value(reopened, "load", 0) == {"report": None}


def test_export_annotated_pgn_after_play_only(ledger):
    ident = insert(ledger)

    def export(analysed):
        msg = {"op": "pgn", "id": ident, "analysed": analysed}
        return json.loads(ledger.command(json.dumps(msg)))

    plain = export(False)["value"]
    assert "error" in export(True)
    complete(ledger, ident)
    reviewed = export(True)["value"]
    game = chess.pgn.read_game(io.StringIO(reviewed))
    assert not game.errors and game.headers["Annotator"] == "Stockfish.js 19 Lite"
    assert [m.uci() for m in game.mainline_moves()] == ["e2e4", "e7e5"]
    assert game.eval() is not None and all(n.eval() is not None for n in game.mainline())
    assert "Engine preferred" in reviewed and export(False)["value"] == plain
    ledger.connect()
    assert "error" in export(True)
    assert export(False)["value"] == plain


def test_incomplete_restart_and_cancel_never_replace_prior_report(ledger):
    ident = insert(ledger)
    prior = complete(ledger, ident)
    start = value(ledger, "start", ident)
    value(ledger, "step", ident, token=start["token"], ply=0, info=line(chess.Board()))
    assert value(ledger, "load", ident) == {"report": prior}
    replacement = value(ledger, "start", ident)
    assert replacement["token"] != start["token"]
    assert "error" in call(ledger, "step", ident, token=start["token"], ply=1, info="")
    value(ledger, "cancel", ident, token=replacement["token"])
    assert ledger._review_run is None
    assert value(ledger, "load", ident) == {"report": prior}


@pytest.mark.parametrize(
    "info",
    [
        "",
        "bestmove e2e4",
        "info depth 8 score cp 12 lowerbound pv e2e4",
        "info depth 8 score cp 12 upperbound pv e2e4",
        "info depth 8 score cp 12 pv e2e5",
        "info depth 8 score cp 12 pv e2e4 e7e4",
        "info depth 8 score cp 12 pv 0000",
        "info depth 8 score cp 12",
        "info depth 8 pv e2e4",
        "info depth 0 score cp 12 pv e2e4",
        "info depth 8 multipv 2 score cp 12 pv e2e4",
        "info depth 8 score cp 12 wdl 300 300 300 pv e2e4",
        "info depth 8 score cp 12 wdl -1 1 1000 pv e2e4",
        "info depth 8 score cp 12 score cp 15 pv e2e4",
        "info depth 8 score mate 0 pv e2e4",
        "info depth 8 score cp 12 pv e2e4\nbestmove e2e4",
        None,
        [],
    ],
)
def test_malformed_or_nonexact_info_cannot_advance(ledger, info):
    start = value(ledger, "start")
    assert "error" in call(ledger, "step", token=start["token"], ply=0, info=info)
    assert ledger._review_run["positions"] == []
    assert value(ledger, "load") == {"report": None}


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("id", True),
        ("id", -1),
        ("id", "0"),
        ("id", 2**63),
        ("ply", True),
        ("ply", -1),
        ("ply", 1),
        ("ply", "0"),
        ("token", "wrong"),
    ],
)
def test_strict_identity_and_sequence(ledger, field, invalid):
    start = value(ledger, "start")
    body = {
        "op": "review",
        "mode": "step",
        "id": 0,
        "token": start["token"],
        "ply": 0,
        "info": line(chess.Board()),
    }
    body[field] = invalid
    assert "error" in json.loads(ledger.command(json.dumps(body)))
    assert ledger._review_run["positions"] == []


@pytest.mark.parametrize(
    "condition",
    [
        "connected",
        "game",
        "draft",
        "candidate",
        "source_error",
        "issue",
        "uncertain",
        "match",
        "opening",
        "stored_draft",
        "stored_live",
    ],
)
def test_all_capture_and_fault_gates(ledger, condition):
    start = value(ledger, "start")
    if condition == "connected":
        ledger.connect()
        assert ledger._review_run is None
    elif condition in {"opening", "stored_draft"}:
        with ledger.store.transaction():
            ledger.store.set_setting("draft" if condition == "stored_draft" else condition, {})
    elif condition == "stored_live":
        with ledger.store.transaction():
            ledger.store.insert(new_game(), live=True)
    else:
        setattr(ledger.rec, condition, True)
    assert "error" in call(ledger, "load")
    assert "error" in call(ledger, "start")
    assert "error" in call(ledger, "step", token=start["token"], ply=0, info=line(chess.Board()))
    assert ledger._review_run is None


@pytest.mark.parametrize("change", ["moves", "revision", "flags", "result"])
def test_game_provenance_rechecked_before_every_step(ledger, change):
    ident = insert(ledger)
    start = value(ledger, "start", ident)
    with ledger.store.transaction():
        game = ledger.store.get(ident)
        if change == "moves":
            game["moves"] = ["d2d4", "d7d5"]
        elif change == "flags":
            game["flags"] = ["Unresolved gap"]
        elif change == "result":
            game["result"] = "1-0"
        ledger.store.save(game)
    assert "error" in call(
        ledger, "step", ident, token=start["token"], ply=0, info=line(chess.Board())
    )
    assert ledger.store.analysis(ident) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"flags": ["gap"]},
        {"draft": True},
        {"moves": []},
        {"moves": ["e2e5"]},
        {"moves": ["0000"]},
        {"start_fen": "invalid"},
    ],
)
def test_ineligible_scores(ledger, overrides):
    game = new_game(moves=["e2e4"])
    game.update(overrides)
    with ledger.store.transaction():
        ident = ledger.store.insert(game)["id"]
    assert "error" in call(ledger, "start", ident)


def test_mate_score_white_view_and_san(ledger):
    board = chess.Board()
    for san in ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6"]:
        board.push_san(san)
    info = mobile._review_info("info depth 8 score mate 1 wdl 1000 0 0 pv h5f7", board)
    from dgtledger.analysis import _position

    position = _position(board, None, info, None)
    assert position["mate"] == 1 and position["cp"] is None
    assert position["line"] == ["Qxf7#"] and position["best"] == "h5f7"


def test_no_subprocess_spawn(ledger, monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        pytest.fail("Phone reviews cannot spawn engine subprocesses")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    complete(ledger)


@pytest.mark.parametrize("score", ["cp 200", "mate -1", "mate 2"])
def test_terminal_pv_must_agree_with_score(score):
    board = chess.Board()
    for san in ["e4", "e5", "Bc4", "Nc6", "Qh5", "Nf6"]:
        board.push_san(san)
    with pytest.raises(ValueError, match="exact legal"):
        mobile._review_info(f"info depth 8 score {score} pv h5f7", board)


def test_mate_black_view_and_optional_wdl():
    from dgtledger.analysis import _position

    board = chess.Board()
    for san in ["f3", "e5", "g4"]:
        board.push_san(san)
    info = mobile._review_info("info depth 8 score mate 1 pv d8h4", board)
    position = _position(board, None, info, None)
    assert position["mate"] == -1 and position["wdl"] is None
    assert position["line"] == ["Qh4#"]


def test_terminal_draw_synthesis(ledger):
    ident = insert(
        ledger,
        start_fen="7k/5K2/8/6Q1/8/8/8/8 w - - 0 1",
    )
    with ledger.store.transaction():
        game = ledger.store.get(ident)
        game["moves"] = ["g5g6"]
        ledger.store.save(game)
    report = complete(ledger, ident)
    last = report["positions"][-1]
    assert last["result"] == "1/2-1/2"
    assert last["cp"] == 0 and last["mate"] is None and last["wdl"] == [0, 1000, 0]


def test_incomplete_loaded_report_is_hidden_without_overwrite(ledger):
    ident = insert(ledger)
    incomplete = {"engine": "Interrupted", "positions": []}
    with ledger.store.transaction():
        ledger.store.put_analysis(ident, incomplete)
    assert value(ledger, "load", ident) == {"report": None}
    assert ledger.store.analysis(ident) == incomplete
