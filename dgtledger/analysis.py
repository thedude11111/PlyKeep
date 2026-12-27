"""Local post-game analysis. Run whole-score or single-position searches on a worker."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress

import chess
import chess.engine

Progress = Callable[[int, int], None]
_TIMEOUT = 5.0  # UCI handshake, configuration and extra time beyond the search budget.
_QUIT_TIMEOUT = 2.0
_LINE_PLIES = 12


def _validate(start_fen: str, moves: list[str]) -> chess.Board:
    if not isinstance(start_fen, str) or not start_fen.strip():
        raise ValueError("Expected a starting FEN")
    board = chess.Board(start_fen)
    if not board.is_valid():
        raise ValueError("The starting position is invalid")
    for ply, uci in enumerate(moves, 1):
        if board.is_game_over():
            raise ValueError(f"Move after the end of the game at ply {ply}")
        try:
            move = board.parse_uci(uci) if isinstance(uci, str) else None
        except ValueError:
            move = None
        if not move or move.uci() != uci:  # parse_uci also accepts null moves.
            raise ValueError(f"Invalid or illegal UCI move at ply {ply}")
        board.push(move)
    return board


async def _search(
    engine: chess.engine.UciProtocol, board: chess.Board, seconds: float
) -> chess.engine.InfoDict:
    # The aggregate AnalysisResult.info merges keys across depths. An earlier
    # lowerbound flag can outlive its score. Keep the last exact principal-line
    # update instead; a secondary MultiPV score evaluates a different root move.
    exact = search = None
    try:
        async with asyncio.timeout(seconds + _TIMEOUT):
            with await engine.analysis(board, chess.engine.Limit(time=seconds)) as search:
                async for info in search:
                    if (
                        "score" in info
                        and info.get("multipv", 1) == 1
                        and not info.get("lowerbound")
                        and not info.get("upperbound")
                    ):
                        exact = info
    except TimeoutError:
        if search is not None and engine.transport is not None:
            # A stalled search has its own completion future. Observe the
            # engine exit before discarding it so its failure is accounted for.
            engine.transport.close()
            done, _ = await asyncio.wait([engine.returncode], timeout=_QUIT_TIMEOUT)
            if done:
                with suppress(chess.engine.EngineError, TimeoutError):
                    async with asyncio.timeout(_QUIT_TIMEOUT):
                        await search.wait()
        raise
    if exact is None:
        raise chess.engine.EngineError("The engine did not return an exact evaluation")
    return exact


def _position(
    board: chess.Board,
    outcome: chess.Outcome | None,
    info: chess.engine.InfoDict,
    previous: dict | None,
) -> dict:
    depth = info.get("depth")
    line = []
    best = None
    if outcome is not None:
        # Mate(0) and MateGiven both serialize to 0. The result preserves the winner.
        cp = 0 if outcome.winner is None else None
        mate = 0 if outcome.winner is not None else None
        wdl = {
            chess.WHITE: [1000, 0, 0],
            chess.BLACK: [0, 0, 1000],
            None: [0, 1000, 0],
        }[outcome.winner]
    else:
        score = info["score"].white()
        cp, mate = score.score(), score.mate()
        wdl = None
        if "wdl" in info:
            white = info["wdl"].white()
            wdl = [white.wins, white.draws, white.losses]
            if sum(wdl) != 1000 or min(wdl) < 0:
                wdl = None
        variation = board.copy(stack=False)
        for move in info.get("pv", [])[:_LINE_PLIES]:
            if not variation.is_legal(move):
                raise chess.engine.EngineError("The engine returned an illegal variation")
            if not line:
                best = move.uci()
            line.append(variation.san_and_push(move))

    loss = swing = None
    if previous is not None:
        # White just moved when Black is to play. Use the actual side even for
        # custom FENs, where odd plies need not be White moves.
        sign = 1 if board.turn == chess.BLACK else -1
        if previous["cp"] is not None and cp is not None:
            loss = max(0, sign * (previous["cp"] - cp))
        if previous["wdl"] is not None and wdl is not None:
            wins, draws, _ = previous["wdl"]
            # Expected score = wins + half the draws. Report percentage points.
            swing = max(0, sign * (2 * (wins - wdl[0]) + draws - wdl[1])) / 20

    return {
        "ply": len(board.move_stack),
        "cp": cp,
        "mate": mate,
        "depth": depth,
        "best": best,
        "line": line,
        "loss": loss,
        "result": outcome.result() if outcome else "*",
        "wdl": wdl,
        "swing": swing,
    }


@asynccontextmanager
async def _session(executable: str):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    async with asyncio.timeout(_TIMEOUT):
        transport, engine = await chess.engine.UciProtocol.popen(executable, creationflags=flags)
    try:
        settings = {"Threads": 1, "Hash": 16, "UCI_ShowWDL": True}
        async with asyncio.timeout(_TIMEOUT):
            await engine.initialize()
            await engine.configure({k: v for k, v in settings.items() if k in engine.options})
            await engine.ping()
        yield engine
    finally:
        try:
            if not engine.returncode.done() and engine.initialized:
                async with asyncio.timeout(_QUIT_TIMEOUT):
                    await engine.quit()
        except (TimeoutError, OSError, chess.engine.EngineError):
            # A dead or unresponsive engine must not mask a search or callback error.
            pass
        finally:
            transport.close()
            # A forced close starts process termination. Keep the loop running
            # until the OS reports the exit and all pipes have disconnected.
            await asyncio.wait([engine.returncode], timeout=_QUIT_TIMEOUT)


def _run(work):
    # A Windows web server can install a selector loop without subprocess support.
    factory = asyncio.ProactorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        try:
            return runner.run(work)
        except TimeoutError as exc:
            if str(exc):
                raise
            raise TimeoutError("The chess engine did not respond within its time limit") from exc


async def _review(
    executable: str, game: chess.Board, seconds: float, progress: Progress | None
) -> dict:
    async with _session(executable) as engine:
        board = game.root()
        positions = []
        total = len(game.move_stack) + 1
        for ply in range(total):
            if ply:
                board.push(game.move_stack[ply - 1])
            outcome = board.outcome()
            info = {} if outcome else await _search(engine, board, seconds)
            positions.append(_position(board, outcome, info, positions[-1] if positions else None))
            if progress is not None:
                progress(ply + 1, total)
        return {
            "engine": engine.id.get("name") or "UCI engine",
            "seconds": seconds,
            "positions": positions,
        }


def evaluate_position(
    executable: str, start_fen: str, moves: list[str], check: Callable[[], None]
) -> dict:
    """Search just the last position, preserving the full repetition history."""
    board = _validate(start_fen, moves)
    if outcome := board.outcome():
        return {
            "engine": "Chess rules",
            "seconds": 0.0,
            "position": _position(board, outcome, {}, None),
        }

    async def search():
        check()  # Recheck after validating the full game history, before launch.
        async with _session(executable) as engine:
            check()  # Capture may have started during engine setup.
            seconds = 0.3
            info = await _search(engine, board, seconds)
            return {
                "engine": engine.id.get("name") or "UCI engine",
                "seconds": seconds,
                "position": _position(board, None, info, None),
            }

    try:
        return _run(search())
    except (OSError, chess.engine.EngineError) as exc:
        raise ValueError("Position review failed. Check your local engine.") from exc


def analyse(
    executable: str,
    start_fen: str,
    moves: list[str],
    *,
    seconds: float = 0.15,
    progress: Progress | None = None,
) -> dict:
    """Review a legal UCI main line from a FEN with one trusted local engine.

    Scores, mate distance and WDL (per 1000) are White-relative. Loss and swing
    describe the preceding mover. Swing measures the drop in engine expected
    score in percentage points. Report completed and total positions through
    progress, including the initial position.
    """
    if not isinstance(executable, str) or not executable.strip():
        raise ValueError("Expected the path of a trusted UCI engine")
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not 0.001 <= seconds <= 60
    ):
        raise ValueError("Use a search budget from 0.001 to 60 seconds per position")
    game = _validate(start_fen, moves)
    return _run(_review(executable, game, seconds, progress))
