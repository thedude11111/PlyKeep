"""Browser regression for the phone's read-only live board on loopback.

Run with the project's development dependencies installed:
    python -m tools.check_live_board [--channel chrome]
"""

import argparse
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from tools.browser_check import dummy_server


def check(channel, screenshots=None):
    with (
        tempfile.TemporaryDirectory(prefix="dgt-live-browser-") as tmp,
        dummy_server(Path(tmp), None) as (url, rt),
        sync_playwright() as pw,
    ):
        now = [100.0]
        rt.phone_live.clock = lambda: now[0]
        sequence = 0

        def update(phase, moves=(), result="*"):
            nonlocal sequence
            sequence += 1
            rt.phone_live.update(
                {
                    "stream": "a" * 32,
                    "seq": sequence,
                    "phase": phase,
                    "moves": list(moves),
                    "result": result,
                }
            )

        browser = pw.chromium.launch(channel=channel, headless=True)
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.set_default_timeout(9000)
        errors, writes = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "response",
            lambda response: (
                errors.append((response.url, response.status)) if response.status >= 400 else None
            ),
        )
        page.on(
            "request",
            lambda request: (
                writes.append((request.method, request.url))
                if request.method not in ("GET", "HEAD")
                else None
            ),
        )
        page.route(
            "**/*",
            lambda route: route.continue_() if route.request.url.startswith(url) else route.abort(),
        )
        page.goto(url)
        expect(page.locator("h1")).to_contain_text("Connect your board")
        counts = rt.store.counts()
        live = page.locator("#phone-live")
        board = live.locator(".board")
        status = page.locator("#phone-live-status")
        moves = page.locator("#phone-live-moves")

        def square(name, description):
            expect(board.locator(f'.sq[aria-label="{name} {description}"]')).to_have_count(1)

        def fits():
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            expect(board.locator(".sq")).to_have_count(64)

        def snap(name):
            if screenshots:
                screenshots.mkdir(parents=True, exist_ok=True)
                page.wait_for_function(
                    "Array.from(document.images).every(img => img.complete && img.naturalWidth)"
                )
                page.screenshot(path=screenshots / f"{name}.png", full_page=True)

        update("ready")
        expect(status).to_contain_text("Ready on phone")
        expect(board).to_have_attribute("aria-label", "Chessboard, White at bottom")
        square("e2", "white pawn")
        fits()
        line = ["e2e4", "e7e5", "g1f3"]
        update("recording", line[:1])
        expect(status).to_contain_text("Recording on phone")
        expect(moves).to_contain_text("e4")
        square("e2", "empty")
        square("e4", "white pawn")
        expect(board.locator(".sq.last")).to_have_count(2)
        expect(board.locator('.sq.last[aria-label="e2 empty"]')).to_have_count(1)
        expect(board.locator('.sq.last[aria-label="e4 white pawn"]')).to_have_count(1)
        expect(page.locator("#phone-live-turn")).to_contain_text("Black to move")
        snap("phone-board")
        live.get_by_role("button", name="Full screen", exact=True).click()
        expect(live.get_by_role("button", name="Exit full screen")).to_be_visible()
        update("recording", line[:2])
        expect(page.locator("#phone-live-position-label")).to_contain_text("1… e5")
        square("e5", "black pawn")
        assert page.evaluate("document.fullscreenElement?.id === 'main'")
        assert board.bounding_box()["height"] > 600
        snap("phone-big")
        live.get_by_role("button", name="Exit full screen").click()
        expect(live.get_by_role("button", name="Full screen", exact=True)).to_be_visible()
        live.locator('[data-action="flip"]').click()
        expect(board).to_have_attribute("aria-label", "Chessboard, Black at bottom")
        update("recording", line)
        expect(moves).to_contain_text("Nf3")
        expect(board).to_have_attribute("aria-label", "Chessboard, Black at bottom")
        square("f3", "white knight")
        expect(board.locator('.sq.last[aria-label="g1 empty"]')).to_have_count(1)
        expect(board.locator('.sq.last[aria-label="f3 white knight"]')).to_have_count(1)
        expect(moves.locator('[aria-current="step"]')).to_contain_text("Nf3")
        expect(live.locator('button.sq, [data-action="square"]')).to_have_count(0)
        expect(live.locator('[data-action="analysis"], [data-action="edit"]')).to_have_count(0)
        page.set_viewport_size({"width": 320, "height": 568})
        fits()
        snap("phone-board-narrow")

        now[0] += 16
        expect(status).to_contain_text("Phone link paused")
        expect(page.locator("#phone-live-position-label")).to_contain_text(
            "Last confirmed position"
        )
        expect(live).to_contain_text("Waiting for the phone to reconnect")
        square("f3", "white knight")
        page.set_viewport_size({"width": 1366, "height": 768})
        snap("phone-paused")
        update("recording", line)
        expect(status).to_contain_text("Recording on phone")
        expect(board).to_have_attribute("aria-label", "Chessboard, Black at bottom")
        update("attention", line)
        expect(status).to_contain_text("Check phone board")
        update("result", line)
        expect(status).to_contain_text("Result on phone")
        update("saved", line, "1-0")
        expect(status).to_contain_text("Game saved on phone")
        expect(page.locator("#phone-live-result")).to_contain_text("1–0")
        snap("phone-saved")
        update("stopped")
        expect(live).to_have_count(0)
        expect(page.locator("h1")).to_contain_text("Connect your board")
        update("checking")
        expect(status).to_contain_text("Checking phone board")
        square("e2", "white pawn")
        update("recording", line)
        expect(status).to_contain_text("Recording on phone")
        now[0] += 61
        expect(live).to_have_count(0)
        expect(page.locator("h1")).to_contain_text("Connect your board")
        assert rt.store.counts() == counts
        assert rt.engine is None and rt.job is None
        assert not writes, writes
        assert not errors, errors
        print(channel, browser.version, "phone live board regression passed")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    check(args.channel, args.screenshots)
