"""Real offline Stockfish worker smoke from APK assets, in isolated desktop Chrome.

No Android runtime, user games, network service, or installed app is accessed.
The ZIP may also be a disposable fixture containing the same assets/ paths.
"""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import chess
from playwright.sync_api import sync_playwright

ORIGIN = "https://appassets.androidplatform.net"
MIME = {".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm"}


def validate_info(line, fen, moves, expected):
    assert re.match(r"^info depth \d+\b", line), line
    assert not re.search(r"\b(?:lowerbound|upperbound)\b", line), line
    score = re.search(r"\bscore (cp|mate) (-?\d+)\b", line)
    assert score, line
    assert re.search(r"\bwdl \d+ \d+ \d+\b", line), line
    board = chess.Board(fen)
    for move in moves:
        board.push_uci(move)
    pv = line.split(" pv ", 1)[1].split()
    assert pv, line
    for move in pv:
        parsed = chess.Move.from_uci(move)
        assert parsed in board.legal_moves, (move, board.fen(), line)
        board.push(parsed)
    if expected:
        assert score[1] == "mate", line
        assert int(score[2]) * expected > 0, line
    return {"kind": score[1], "score": int(score[2]), "pv_plies": len(pv)}


def check(apk, channel="chrome"):
    with ZipFile(apk) as assets, sync_playwright() as pw:
        index = assets.read("assets/index.html").decode()
        csp = re.search(
            r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]+)"',
            index,
            re.IGNORECASE,
        )
        assert csp, "APK must declare its same-origin CSP"
        html = (
            '<!doctype html><meta http-equiv="Content-Security-Policy" content="'
            + csp[1]
            + '"><script src="engine.js"></script>'
        )
        browser = pw.chromium.launch(channel=channel, headless=True)
        context = browser.new_context(service_workers="block")
        requests, errors = [], []

        def serve(route):
            url = urlsplit(route.request.url)
            assert f"{url.scheme}://{url.netloc}" == ORIGIN, route.request.url
            name = unquote(url.path).lstrip("/")
            assert name.startswith("assets/") and ".." not in name.split("/"), name
            requests.append(name)
            if name == "assets/engine-smoke.html":
                return route.fulfill(body=html, content_type="text/html")
            try:
                body = assets.read(name)
            except KeyError:
                return route.abort()
            return route.fulfill(
                body=body, content_type=MIME.get(Path(name).suffix, "application/octet-stream")
            )

        context.route("**/*", serve)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(ORIGIN + "/assets/engine-smoke.html")
        page.evaluate("async () => { window.engine = new OfflineEngine(); await engine.start(); }")
        results = []
        cases = [
            (chess.STARTING_FEN, ["e2e4", "e7e5", "g1f3"], 0),
            ("7k/p7/5KQ1/8/8/8/8/8 w - - 0 1", [], 1),
            ("7k/p7/5KQ1/8/8/8/8/8 b - - 0 1", [], -1),
            (chess.STARTING_FEN, ["d2d4", "d7d5"], 0),
        ]
        for fen, moves, expected in cases:
            line = page.evaluate("([fen,moves]) => engine.search(fen,moves)", [fen, moves])
            results.append(validate_info(line, fen, moves, expected))
        checks = page.evaluate(
            """async fen => {
              const rejected = async fn => { try { await fn(); return false; } catch (_) { return true; } };
              const badFen = await rejected(() => engine.search(fen + '\\ngo infinite', []));
              const badMove = await rejected(() => engine.search(fen, ['e2e4\\ngo infinite']));
              const first = engine.search(fen, []);
              const cancelled = first.then(() => false, () => true);
              const busy = await rejected(() => engine.search(fen, []));
              engine.close();
              const closed = await rejected(() => engine.search(fen, []));
              const newEngine = new OfflineEngine();
              const starting = newEngine.start().then(() => false, () => true);
              newEngine.close();
              return {badFen, badMove, busy, closed, cancel: await cancelled, startupCancel: await starting};
            }""",
            chess.STARTING_FEN,
        )
        assert all(checks.values()), checks
        assert any(name.endswith(".wasm") for name in requests), requests
        assert not errors, errors
        # An unavailable worker is a bounded rejection, never a hung promise.
        context.route("**/stockfish/stockfish-19-lite-single.js", lambda route: route.abort())
        failed = page.evaluate(
            """async () => {
              const broken = new OfflineEngine();
              try { await broken.start(); return false; } catch (_) { return true; }
              finally { broken.close(); }
            }"""
        )
        assert failed
        boundaries = page.evaluate(
            """async fen => {
              const RealWorker = window.Worker, realTimer = window.setTimeout;
              const instances = [];
              let mode = 'normal';
              window.Worker = class {
                constructor() { instances.push(this); }
                postMessage(command) {
                  const send = data => queueMicrotask(() => this.onmessage?.({data}));
                  if (command === 'uci' && mode !== 'stall-start') send('uciok');
                  if (command === 'isready') send('readyok');
                  if (command === 'go nodes 15000' && mode === 'normal') {
                    send('info depth 1 score cp 10 wdl 2 996 2 pv a2a3');
                    send('info depth 2 score cp 20 lowerbound wdl 3 995 2 pv a2a3');
                    send('info depth 3 score cp 30 wdl 4 994 2');
                    send('bestmove a2a3');
                  }
                }
                terminate() { this.terminated = true; }
              };
              const rejects = async fn => { try { await fn(); return false; } catch (_) { return true; } };
              try {
                const test = new OfflineEngine(); await test.start();
                const exact = await test.search(fen, []);
                test.close();
                mode = 'stall-search';
                const crash = new OfflineEngine(); await crash.start();
                const crashed = rejects(() => crash.search(fen, []));
                instances.at(-1).onerror({preventDefault() {}});
                window.setTimeout = (fn, delay) => realTimer(fn, delay === 30000 ? 5 : delay);
                const stalled = new OfflineEngine(); await stalled.start();
                const searchStall = await rejects(() => stalled.search(fen, []));
                mode = 'stall-start';
                const startupStall = await rejects(() => new OfflineEngine().start());
                return {filter: exact === 'info depth 1 score cp 10 wdl 2 996 2 pv a2a3',
                        crash: await crashed, searchStall, startupStall,
                        terminated: instances.every(worker => worker.terminated)};
              } finally { window.Worker = RealWorker; window.setTimeout = realTimer; }
            }""",
            chess.STARTING_FEN,
        )
        assert all(boundaries.values()), boundaries
        browser.close()
        return {
            "evaluations": results,
            "checks": checks,
            "worker_failure": failed,
            "boundaries": boundaries,
            "local_requests": len(requests),
            "csp": csp[1],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    print(json.dumps(check(args.apk, args.channel), indent=2))
