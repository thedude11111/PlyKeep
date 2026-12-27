"""Disposable UCI stream tests, including a local Python subprocess in place of Stockfish."""

import asyncio
import json
import sys

import chess
import chess.engine
import pytest

from dgtledger import analysis


def _info(cp=0, *, turn=chess.WHITE, mate=None, wdl=None, line="", depth=10):
    score = chess.engine.Mate(mate) if mate is not None else chess.engine.Cp(cp)
    info = {
        "score": chess.engine.PovScore(score, turn),
        "pv": [chess.Move.from_uci(m) for m in line.split()],
        "depth": depth,
    }
    if wdl is not None:
        info["wdl"] = chess.engine.PovWdl(chess.engine.Wdl(*wdl), turn)
    return info


class _Engine:
    def __init__(self):
        self.id = {"name": "Test UCI"}
        self.options = {"Threads": None, "Hash": None, "UCI_ShowWDL": None}
        self.opened = self.closed = self.quit_called = False
        self.responses = []
        self.calls = []
        self.failure = None

    async def open(self, path, **kwargs):
        assert path == "engine path"
        self.opened = True
        self.returncode = asyncio.get_running_loop().create_future()
        self.transport = self
        return self, self

    async def initialize(self):
        self.initialized = True

    async def configure(self, options):
        self.settings = options
        if self.failure == "configure":
            raise chess.engine.EngineError("Configuration failed")

    async def ping(self):
        if self.failure == "ping":
            raise chess.engine.EngineTerminatedError("Readiness check failed")

    async def analysis(self, board, limit):
        self.calls.append((board.copy(), limit.time))

        self.search = chess.engine.AnalysisResult()
        if self.failure == "search":
            self.search.set_exception(chess.engine.EngineTerminatedError("Search failed"))
        elif self.failure != "hang":
            for frame in self.responses.pop(0) if self.responses else [_info()]:
                self.search.post(frame)
            self.search.set_finished(chess.engine.BestMove(None, None))
        return self.search

    async def quit(self):
        self.quit_called = True
        if self.failure in ("search", "quit"):
            raise chess.engine.EngineTerminatedError("Already exited")

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.failure == "hang":
            self.search.set_exception(chess.engine.EngineTerminatedError("Stopped"))
        self.returncode.set_result(0)


@pytest.fixture
def engine(monkeypatch):
    fake = _Engine()
    monkeypatch.setattr(chess.engine.UciProtocol, "popen", fake.open)
    return fake


def review(moves=(), fen=chess.STARTING_FEN, **kwargs):
    return analysis.analyse("engine path", fen, list(moves), **kwargs)


def test_mainline_score_perspective_and_loss(engine):
    engine.responses = [
        [_info(41, wdl=[375, 500, 125], line="e2e4 e7e5 g1f3")],
        [_info(61, turn=chess.BLACK, wdl=[600, 300, 100], line="d7d5")],
        [_info(31, wdl=[450, 500, 50])],
        [_info(-90, turn=chess.BLACK)],
    ]
    progress = []
    moves = ["e2e4", "e7e5", "g1f3"]
    result = review(moves, seconds=0.02, progress=lambda done, n: progress.append((done, n)))
    assert result["engine"] == "Test UCI"
    assert result["seconds"] == 0.02
    rows = result["positions"]
    assert [p["ply"] for p in rows] == [0, 1, 2, 3]
    assert [p["cp"] for p in rows] == [41, -61, 31, 90]
    assert [p["loss"] for p in rows] == [None, 102, 92, 0]
    assert [p["swing"] for p in rows] == [None, 37.5, 45, None]
    assert rows[1]["wdl"] == [100, 300, 600]
    assert rows[0]["best"] == "e2e4"
    assert rows[0]["line"] == ["e4", "e5", "Nf3"]
    assert rows[2]["best"] is None
    assert rows[2]["line"] == []
    assert all(p["mate"] is None and p["result"] == "*" for p in rows)
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert all(seconds == 0.02 for _, seconds in engine.calls)
    assert [m.uci() for m in engine.calls[-1][0].move_stack] == moves
    assert engine.settings == {"Threads": 1, "Hash": 16, "UCI_ShowWDL": True}
    assert engine.closed and engine.quit_called
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_castling_and_black_to_move_first(engine):
    engine.responses = [[_info(-20, turn=chess.BLACK, line="e8g8")], [_info(60)]]
    rows = review(["e8g8"], "4k2r/8/8/8/8/8/8/4K3 b k - 0 35")["positions"]
    assert rows[0]["line"] == ["O-O"]
    assert rows[1]["loss"] == 40
    assert rows[1]["ply"] == 1


@pytest.mark.parametrize(
    "fen,moves,uci,san,turn,winner,mate",
    [
        (chess.STARTING_FEN, ["f2f3", "e7e5", "g2g4"], "d8h4", "Qh4#", chess.BLACK, "0-1", -1),
        ("7k/8/5KQ1/8/8/8/8/8 w - - 0 1", [], "g6g7", "Qg7#", chess.WHITE, "1-0", 1),
    ],
)
def test_mate_score_and_terminal_winner(engine, fen, moves, uci, san, turn, winner, mate):
    engine.responses = [[_info()]] * len(moves) + [[_info(mate=1, line=uci, turn=turn)]]
    rows = review(moves + [uci], fen)["positions"]
    assert len(engine.calls) == len(rows) - 1
    assert rows[-2]["line"] == [san]
    assert rows[-2]["mate"] == mate
    assert rows[-1]["mate"] == 0
    assert rows[-1]["result"] == winner
    assert rows[-1]["best"] is None and rows[-1]["line"] == []
    assert rows[-1]["depth"] is None
    assert all(p["cp"] is None and p["loss"] is None for p in rows[-2:])


def test_terminal_draw_uses_history_and_preserves_claimable_positions(engine):
    repeated = ["g1f3", "g8f6", "f3g1", "f6g8"] * 4
    rows = review(repeated)["positions"]
    assert len(engine.calls) == 16
    assert rows[8]["result"] == "*"
    assert rows[-1]["result"] == "1/2-1/2"
    assert rows[-1]["wdl"] == [0, 1000, 0]
    assert rows[-1]["cp"] == 0 and rows[-1]["mate"] is None


def test_exact_score_survives_interleaved_bounds_and_missing_optional_fields(engine):
    engine.options = {}
    engine.responses = [
        [
            {"depth": 1},
            dict(_info(-900), lowerbound=True),
            _info(12, depth=6),
            _info(7, depth=8, line="d2d4"),
            dict(_info(300), upperbound=True),
        ]
    ]
    pos = review()["positions"][0]
    assert (pos["depth"], pos["cp"], pos["best"]) == (8, 7, "d2d4")
    assert engine.settings == {}
    assert pos["wdl"] is None and pos["swing"] is None


@pytest.mark.parametrize(
    "fen,moves",
    [
        ("not a FEN", []),
        ("8/8/8/8/8/8/8/8 w - - 0 1", []),
        (chess.STARTING_FEN, ["e2e4", "e7e4"]),
        (chess.STARTING_FEN, ["0000"]),
        (chess.STARTING_FEN, ["Nf3"]),
        ("7k/8/8/8/8/8/8/K7 w - - 0 1", ["a1a2"]),
    ],
)
def test_rejects_bad_games_before_starting_engine(engine, fen, moves):
    with pytest.raises(ValueError):
        review(moves, fen)
    assert not engine.opened


@pytest.mark.parametrize("budget", [0, -1, True, float("inf"), float("nan"), 61])
def test_rejects_unbounded_search_before_starting_engine(engine, budget):
    with pytest.raises(ValueError):
        review(seconds=budget)
    assert not engine.opened


@pytest.mark.parametrize("stage", ["configure", "ping", "search"])
def test_engine_failure_closes_transport_and_keeps_original_error(engine, stage):
    engine.failure = stage
    with pytest.raises(chess.engine.EngineError, match="failed"):
        review()
    assert engine.quit_called and engine.closed


def test_hung_search_has_a_deadline(engine, monkeypatch):
    monkeypatch.setattr(analysis, "_TIMEOUT", 0.025)
    engine.failure = "hang"
    with pytest.raises(TimeoutError, match="time limit"):
        review(seconds=0.001)
    assert engine.closed and engine.returncode.done()


def test_callback_can_abort_remaining_work(engine):
    def cancel(done, total):
        raise RuntimeError("Recording restarted")

    engine.failure = "quit"
    with pytest.raises(RuntimeError, match="Recording restarted"):
        review(["g1f3"], progress=cancel)
    assert len(engine.calls) == 1 and engine.closed


@pytest.mark.parametrize("stream", [[], [dict(_info(), lowerbound=True)], [_info(line="d2d8")]])
def test_unusable_engine_output_is_never_invented(engine, stream):
    engine.responses = [stream]
    with pytest.raises(chess.engine.EngineError):
        review()
    assert engine.closed


@pytest.mark.parametrize("hang_on_quit", [False, True])
def test_uci_stream_over_stdio_from_worker_thread(monkeypatch, hang_on_quit):
    from concurrent.futures import ThreadPoolExecutor

    # One minimal UCI dialogue tests the subprocess loop, real UCI parser,
    # move history, bound filtering and graceful shutdown without a binary.
    script = """
import sys
import time
for raw in sys.stdin:
    line = raw.strip()
    if line == 'uci':
        print('id name Offline fixture')
        print('option name UCI_ShowWDL type check default false')
        print('uciok')
    elif line.startswith('setoption'):
        assert line == 'setoption name UCI_ShowWDL value true'
    elif line == 'isready':
        print('readyok')
    elif line.startswith('position'):
        position = line
    elif line.startswith('go'):
        assert line == 'go movetime 150'
        if position == 'position startpos':
            print('info depth 6 score cp 51 wdl 400 500 100 pv e2e4 e7e5')
            print('bestmove e2e4')
        else:
            assert position == 'position startpos moves e2e4'
            print('info depth 5 score cp -70 upperbound pv c7c5')
            print('info depth 6 score cp -40 wdl 150 600 250 pv e7e5 g1f3')
            print('bestmove e7e5')
    elif line == 'quit':
        if sys.argv[1] == 'hang':
            time.sleep(6)
        break
"""
    real_open = chess.engine.UciProtocol.popen
    processes = []

    async def open_fixture(path, **kwargs):
        assert path == "engine path"
        command = [sys.executable, "-I", "-u", "-c", script, "hang" if hang_on_quit else "normal"]
        transport, protocol = await real_open(command, **kwargs)
        processes.append(transport)
        return transport, protocol

    monkeypatch.setattr(chess.engine.UciProtocol, "popen", staticmethod(open_fixture))
    if hang_on_quit:
        monkeypatch.setattr(analysis, "_QUIT_TIMEOUT", 0.5)
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(review, ["e2e4"]).result(timeout=15)
    assert result["engine"] == "Offline fixture"
    start, after = result["positions"]
    assert start["best"] == "e2e4"
    assert after["cp"] == 40 and after["loss"] == 11
    assert after["line"] == ["e5", "Nf3"]
    assert after["wdl"] == [250, 600, 150]
    assert len(processes) == 1
    code = processes[0].get_returncode()
    assert code is not None
    assert (code != 0) == hang_on_quit
