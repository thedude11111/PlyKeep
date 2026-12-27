"""Browser regression for the phone's read-only live board on loopback.

Run with the project's development dependencies installed:
    python -m tools.check_live_board [--channel chrome]
"""

import argparse
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from tools.browser_check import dummy_server


def check_resume(page, url, update):
    # Freeze the normal 700 ms timer so it cannot repair a missed resume.
    start = datetime.now(UTC)
    page.clock.install(time=start)
    page.clock.pause_at(start + timedelta(seconds=1))
    update("recording", ["e2e4"])
    page.goto(url)
    live = page.locator("#phone-live")
    moves = live.locator("#phone-live-moves")
    status = live.locator("#phone-live-status")
    expect(moves).to_contain_text("e4")
    live.locator('[data-action="flip"]').click()
    reads = []
    page.on("request", lambda r: reads.append(r) if r.url == url + "api/state" else None)

    def hold_status():
        # A completed response can sit in a suspended tab even after cancellation.
        page.evaluate("""() => {
            const original = window.fetch;
            window.fetch = async (...args) => {
                if (args[0] !== "/api/state") return original(...args);
                window.fetch = original;
                const body = await (await original(...args)).json();
                await new Promise(resolve => {
                    window.release = resolve;
                    console.debug("Status buffered");
                });
                return Response.json(body);
            };
        }""")
        with page.expect_console_message(lambda message: message.text == "Status buffered"):
            page.clock.run_for(700)

    update("recording", ["e2e4", "e7e5"])
    hold_status()
    page.evaluate("""() => {
        Object.defineProperty(document, "hidden", {configurable:true, value:true});
        document.dispatchEvent(new Event("visibilitychange"));
    }""")
    update("recording", ["d2d4"])
    page.clock.run_for(700)
    assert len(reads) == 1
    page.evaluate("""() => {
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("focus"));
    }""")
    expect(moves).to_contain_text("d4")
    page.evaluate("window.release()")
    expect(status).to_have_text("Recording on phone")
    expect(moves).to_contain_text("d4")
    assert len(reads) == 2

    # The wall clock can advance before either browser timers or focus resume.
    update("recording", ["d2d4", "d7d5"])
    hold_status()
    page.clock.set_system_time(start + timedelta(minutes=1))
    page.evaluate("window.release()")
    expect(status).to_have_text("Windows app unreachable")
    expect(moves).not_to_contain_text("d5")
    update("recording", ["c2c4"])
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(moves).to_contain_text("c4")
    assert len(reads) == 4

    # An unchanged snapshot must also clear the warning on the first good reply.
    page.route(url + "api/state", lambda route: route.abort(), times=1)
    page.clock.run_for(700)
    expect(status).to_have_text("Windows app unreachable")
    expect(moves).to_contain_text("c4")
    page.clock.run_for(700)
    expect(status).to_have_text("Recording on phone")
    assert len(reads) == 6

    # A visible window can regain focus without a visibility event. A sleeping
    # PC can also wake with no window event before the next interval.
    for wake, move, san in [("focus", "g1f3", "Nf3"), ("timer", "d2d4", "d4")]:
        before = len(reads)
        update("recording", ["e2e4", "e7e5"])
        hold_status()
        update("recording", [move])
        if wake == "focus":
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        else:
            page.clock.fast_forward(30000)
        expect(moves).to_contain_text(san)
        page.evaluate("window.release()")
        expect(moves).to_contain_text(san)
        expect(status).to_have_text("Recording on phone")
        assert len(reads) == before + 2
    expect(live.locator(".board")).to_have_attribute("aria-label", "Chessboard, Black at bottom")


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
        check_resume(page, url, update)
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
