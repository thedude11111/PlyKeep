"""Review a session, stop a review and resume play using real local Stockfish.

Run python -m tools.multi_review_check [--channel msedge] [--engine PATH].
All games and serial inputs are synthetic. The disposable app uses loopback only.
"""

import argparse
import tempfile
import time
from contextlib import closing
from pathlib import Path

import chess
from playwright.sync_api import expect, sync_playwright

from dgtledger.library import example, import_pgn
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.runtime import engine_path
from tools.browser_check import dummy_server
from tools.review_guard_check import play

SCORES = """[Event "Evening session"]
[White "Éloïse"]
[Black "Sam"]
[Result "1/2-1/2"]

1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 1/2-1/2

[Event "Evening session"]
[White "Sam"]
[Black "Éloïse"]
[Result "1/2-1/2"]

1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. Bg5 Be7 5. e3 O-O 6. Nf3 Nbd7 1/2-1/2

[Event "Later game"]
[White "Noor"]
[Black "Jules"]
[Result "1-0"]

1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. O-O Nf6 5. d3 d6 6. Nc3 O-O
7. Bg5 h6 8. Bh4 g5 9. Nxg5 hxg5 10. Bxg5 1-0

[Event "Reconnect"]
[DGTStatus "Sensor gap - verify moves"]

1. c4 e6 *

[Event "Earlier game"]
[Result "0-1"]

1. f3 e5 2. g4 Qh4# 0-1
"""


def seed(runtime):
    store = runtime.store
    first, second, later, gap, saved = import_pgn(store, SCORES)["ids"]
    sample = example(store)
    assert store.get(gap)["flags"] and store.get(sample)["source"] == "sample"
    runtime.review(saved, 0.15)
    runtime.worker.join(timeout=20)
    assert runtime.status()["job"]["state"] == "done"
    return first, second, later, saved


def verify_review(store, game_id):
    game = store.get(game_id)
    review = store.analysis(game_id)
    assert "Stockfish" in review["engine"] and review["seconds"] == 0.15
    assert len(review["positions"]) == len(game["moves"]) + 1
    board = chess.Board(game["start_fen"])
    for ply, position in enumerate(review["positions"]):
        if ply:
            board.push_uci(game["moves"][ply - 1])
        assert position["ply"] == ply
        if position["best"]:
            assert board.parse_uci(position["best"]) in board.legal_moves
    return len(review["positions"])


def exercise(page, url, runtime, out):
    first, second, later, saved = seed(runtime)
    store = runtime.store
    scores = {row["id"]: export_pgn(store.get(row["id"])) for row in store.listing()}
    original = store.analysis(saved)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    page.set_default_timeout(8000)
    page.goto(url + "#library")
    session = page.locator("#review-session")
    picker = page.locator("dialog")
    boxes = picker.locator('input[name="game"]')

    def snap(name):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
        if picker.is_visible():
            assert picker.evaluate("d => d.scrollWidth <= d.clientWidth"), name
        if out:
            out.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=out / f"{name}.png", full_page=True)

    def choose(ids):
        page.locator('[data-action="review-games"]').click()
        expect(picker).to_be_visible()
        expect(boxes).to_have_count(len(ids))
        assert {int(box.input_value()) for box in boxes.all()} == set(ids)
        assert all(box.is_checked() for box in boxes.all())

    def start(ids):
        with page.expect_response("**/api/review-games") as reply:
            picker.locator('[type="submit"]').click()
        assert reply.value.ok, reply.value.text()
        items = reply.value.request.post_data_json["games"]
        assert {row["id"] for row in items} == set(ids)
        for item in items:
            game = store.get(item["id"])
            assert all(item[key] == game[key] for key in ("uid", "revision"))
        expect(picker).not_to_be_visible()
        expect(session.locator("progress")).to_be_visible()

    def completed(status, number):
        deadline = time.monotonic() + 30
        while runtime.worker.is_alive() and time.monotonic() < deadline:
            page.wait_for_timeout(100)
        job = runtime.status()["job"]
        assert job["state"] == status and job["completed"] == number, job
        expect(session.locator("progress:visible")).to_have_count(0)

    expect(page.locator(".game-card")).to_have_count(6)
    search = page.locator("#search")
    search.fill("Evening session")
    expect(page.locator(".game-card")).to_have_count(2)
    choose([first, second])
    page.keyboard.press("Escape")
    search.fill("")
    expect(page.locator(".game-card")).to_have_count(6)
    choose([first, second, later])
    snap("review-picker")
    picker.locator('[data-action="select-reviews"]').click()
    expect(picker.locator('[type="submit"]')).to_be_disabled()
    picker.locator('[data-action="select-reviews"]').click()
    expect(picker.locator('input[name="game"]:checked')).to_have_count(3)
    picker.locator(f'input[value="{later}"]').uncheck()
    start([first, second])
    snap("review-running")
    page.reload()
    expect(session.locator("progress")).to_be_visible()
    completed("done", 2)
    expect(session).to_contain_text("2 of 2 saved")
    for game_id in (first, second):
        expect(page.locator(f'.game-card[href="#game/{game_id}"]')).to_contain_text("Analysed")
    positions = sum(verify_review(store, i) for i in (first, second))
    assert not store.analysis(later)
    snap("review-finished")

    page.locator(f'.game-card[href="#game/{first}"]').click()
    page.locator('.seg [data-action="analysis"]').click()
    expect(page.locator(".evaluation")).to_be_visible()
    with page.expect_download() as download:
        page.locator('[data-action="annotated"]').click()
    pgn = Path(download.value.path()).read_text(encoding="utf-8")
    assert "[%eval" in pgn and parse_pgn(pgn)[0]["moves"] == store.get(first)["moves"]

    page.set_viewport_size({"width": 320, "height": 568})
    page.locator("#nav-library").click()
    choose([later])
    snap("review-picker-phone")
    start([later])
    snap("review-running-phone")
    token = runtime.status()["job"]["token"]
    with page.expect_request("**/api/cancel") as cancel:
        session.locator('[data-action="cancel"]').click()
    assert cancel.value.post_data_json["token"] == token
    completed("cancelled", 0)
    expect(session).to_contain_text("0 of 1 saved")
    assert not store.analysis(later)
    choose([later])
    start([later])
    play(runtime)
    completed("cancelled", 0)
    expect(page.locator("#top-status")).to_have_text("Recording")
    expect(page.locator('[data-action="review-games"]')).to_be_hidden()
    expect(session).to_be_hidden()
    page.locator(f'.game-card[href="#game/{first}"]').click()
    page.locator('.seg [data-action="analysis"]').click()
    expect(page.locator("main .inset")).to_contain_text("unlock analysis")
    expect(page.locator(".evaluation:visible, .chart:visible, .arrows:visible")).to_have_count(0)
    assert "Stockfish" not in page.locator("body").aria_snapshot()
    assert runtime.rec.game["moves"] == ["e2e4"]
    assert original == store.analysis(saved)
    assert {i: export_pgn(store.get(i)) for i in scores} == scores
    assert {i for i in scores if store.analysis(i)} == {first, second, saved}
    assert not errors, errors
    print(original["engine"], positions, "new positions, reload, PGN, stop, live capture passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", help="Trusted Stockfish executable")
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    engine = engine_path(args.engine)
    if not engine:
        parser.error("Install Stockfish or use --engine PATH")
    with (
        tempfile.TemporaryDirectory(prefix="dgt-reviews-") as tmp,
        dummy_server(Path(tmp), engine) as (url, runtime),
        sync_playwright() as pw,
        closing(pw.chromium.launch(channel=args.channel, headless=True)) as browser,
    ):
        print(args.channel, browser.version)
        page = browser.new_page(viewport={"width": 1280, "height": 840}, accept_downloads=True)
        exercise(page, url, runtime, args.out)


if __name__ == "__main__":
    main()
