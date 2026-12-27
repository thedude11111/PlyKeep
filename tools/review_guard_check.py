"""Playwright review/recording races on a simulated board and temporary database.

Run python -m tools.review_guard_check [--channel msedge] [--engine PATH].
Use a trusted local Stockfish. No physical port is opened.
"""

import argparse
import asyncio
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import chess
from playwright.async_api import async_playwright, expect

from dgtledger.library import example
from dgtledger.runtime import engine_path
from tools.browser_check import dummy_server, dump


@asynccontextmanager
async def hold(page, endpoint):
    """Pause one completed response before delivery. Other requests keep running."""
    url = page.url.partition("#")[0] + "api/" + endpoint
    received = asyncio.get_running_loop().create_future()
    release = asyncio.Event()
    sent = asyncio.Event()
    claimed = False

    async def intercept(route):
        nonlocal claimed
        if claimed:
            await route.continue_()
            return
        claimed = True
        reply = await route.fetch()
        received.set_result(await reply.json())
        await release.wait()
        try:
            await route.fulfill(response=reply)
        finally:
            sent.set()

    await page.route(url, intercept)
    try:
        yield received, release.set
    finally:
        release.set()
        if received.done() and not received.cancelled():
            await asyncio.wait_for(sent.wait(), 5)
        await page.unroute(url, intercept)


def action(page, name):
    return page.locator(f'[data-action="{name}"]:visible').first


@asynccontextmanager
async def held_evaluation(page):
    async with hold(page, "games/1/evaluate") as (score, release):
        await action(page, "evaluate").click()
        result = await score
        assert result["position"]["best"]
        yield release


async def open_trial(page, url):
    await page.goto(url + "#game/1")
    await expect(action(page, "try")).to_be_visible()
    await page.keyboard.press("Home")
    await action(page, "try").click()
    for square in ("e2", "e4"):
        await page.locator(f'button.sq[data-index="{square}"]').click()
    await expect(page.locator(".trial .variation")).to_have_text("1. e4")


async def evaluate(page):
    await action(page, "evaluate").click()
    await expect(page.locator(".trial .evaluation")).to_be_visible(timeout=18000)
    await expect(page.locator("#review-text")).to_contain_text("Stockfish")


async def assert_locked(page, status="Recording"):
    await expect(page.locator("#top-status")).to_have_text(status)
    await expect(
        page.locator(".trial:visible, .evaluation:visible, .arrows:visible")
    ).to_have_count(0)
    assert "Stockfish" not in await page.locator("body").aria_snapshot()
    await expect(page.locator("#review-text")).to_be_empty()


def play(runtime, line="e4", *, connect=True):
    """Advance the simulated sensor clock under the recorder lock."""
    rec, board = runtime.rec, chess.Board()
    now = time.monotonic()
    with runtime.store.lock:
        if connect:
            rec.status("connected", "Simulated board", now=now - 2)
            rec.feed(dump(board), now=now - 1)
        for i, san in enumerate(line.split()):
            board.push_san(san)
            rec.feed(dump(board), now=now + i)
            rec.tick(now=now + i + 0.8)
        assert rec.game["moves"] == [m.uci() for m in board.move_stack]


async def other_tab_edit(page):
    second = await page.context.new_page()
    await second.goto(page.url)
    await expect(action(second, "note")).to_be_visible()
    await second.keyboard.press("Home")
    await action(second, "note").click()
    await second.locator("dialog textarea").fill("Another tab")
    await second.locator("dialog [type=submit]").click()
    await expect(second.locator("dialog")).to_be_hidden()
    await second.close()


async def stale_score(page, runtime):
    async with held_evaluation(page) as release_score, hold(page, "state") as (state, _):
        prior = await state
        assert not prior["blocked"]
        # Watch for a flash of advice even if a later refresh clears it.
        await page.evaluate("""() => {
            window.scoreShown = false;
            new MutationObserver(() => {
                const score = document.querySelector(".evaluation");
                if (score?.checkVisibility({visibilityProperty:true, opacityProperty:true}))
                    window.scoreShown = true;
            }).observe(document.body, {childList:true, subtree:true});
        }""")
        play(runtime)
        release_score()
        await page.wait_for_function(
            "() => window.scoreShown || "
            "document.querySelector('#top-status').textContent === 'Recording'"
        )
        assert not await page.evaluate("() => window.scoreShown"), "Stale evaluation shown after e4"
        await assert_locked(page)
    assert runtime.store.analysis(1) is None


async def tab_return(page, runtime):
    await evaluate(page)
    # Headless Chromium keeps both tabs visible. Simulate the visibility events.
    await page.evaluate("""() => {
        Object.defineProperty(document, "hidden", {configurable:true, value:true});
        document.dispatchEvent(new Event("visibilitychange"));
    }""")
    async with hold(page, "state") as (pending, _):
        play(runtime)
        await page.evaluate("""() => {
            delete document.hidden;
            document.dispatchEvent(new Event("visibilitychange"));
        }""")
        fresh = await pending
        assert fresh["blocked"]
        await expect(page.locator("#checking")).to_be_visible()
        assert not await page.locator(".evaluation").is_visible()
        assert "Stockfish" not in await page.locator("body").aria_snapshot()
    await expect(page.locator("#checking")).to_be_hidden()
    await assert_locked(page)


async def slow_game_refresh(page, runtime):
    await evaluate(page)
    async with hold(page, "games/1") as (pending, _):
        await other_tab_edit(page)
        changed = await pending
        assert changed["annotations"]["0"]["text"] == "Another tab"
        play(runtime)
        await assert_locked(page)


async def stalled_evaluation(page, runtime):
    async with held_evaluation(page):
        await page.locator("#nav-board").click()
        await page.locator("#port").select_option("DEMO")
        await action(page, "connect").click()
        await expect(page.locator("h1")).to_have_text("Ready to play")
        play(runtime, "e4 e5 Nf3 Nc6", connect=False)
        await expect(page.locator("#moves")).to_contain_text("Nc6")
        await action(page, "finish").click()
        await expect(page.locator("dialog")).to_be_visible()


async def paused_note(page, runtime):
    async with held_evaluation(page):
        # The old response must not leave the replacement control disabled.
        previous = await action(page, "evaluate").element_handle()
        await other_tab_edit(page)
        await page.wait_for_function("button => !button.isConnected", arg=previous)
    await expect(action(page, "evaluate")).to_be_enabled()
    await expect(page.locator(".evaluation")).to_be_hidden()
    await evaluate(page)
    await action(page, "note-line").click()
    note = page.locator("dialog textarea")
    await expect(note).to_have_value("Another tab\nVariation · 1. e4")
    await note.fill("Still writing\nVariation · 1. e4")
    await page.locator("dialog [name=starred]").check()
    await page.route("**/api/state", lambda route: route.abort())
    await assert_locked(page, "Offline")
    await expect(page.locator("dialog")).to_be_hidden()
    await page.unroute("**/api/state")
    await action(page, "resume-note").click()
    await expect(note).to_have_value("Still writing\nVariation · 1. e4")
    await expect(page.locator("dialog [name=starred]")).to_be_checked()
    assert runtime.store.get(1)["annotations"]["0"]["text"] == "Another tab"


async def delayed_save(page, runtime):
    """Edits made while a write or its subsequent refresh is in flight must not vanish."""
    await action(page, "note-line").click()
    form = page.locator("dialog form")
    submit = form.locator("[type=submit]")
    words = "Try this\nVariation · 1. e4"
    await form.locator("textarea").fill(words)
    await form.locator("[name=starred]").check()
    async with (
        hold(page, "games/1/note") as (saved, release),
        hold(page, "games/1") as (refreshed, _),
    ):
        await submit.click()
        await saved
        await expect(form.locator("textarea")).not_to_be_editable()
        await expect(form.locator("[name=starred]")).to_be_disabled()
        await page.keyboard.press("Escape")
        await expect(form).to_be_visible()
        release()
        assert (await refreshed)["annotations"]["0"] == {"text": words, "starred": True}
        await expect(form.locator("textarea")).not_to_be_editable()
    await expect(form).to_be_hidden()
    await action(page, "edit").click()
    await form.locator("textarea").fill("Details to retry")
    await page.route("**/api/games/1/edit", lambda route: route.abort(), times=1)
    await submit.click()
    await expect(form.locator("#form-error")).to_be_visible()
    await expect(form.locator("textarea")).to_have_value("Details to retry")
    await form.locator("textarea").fill("Saved after retry")
    async with hold(page, "games/1/edit") as (retry, _):
        await submit.click()
        await retry
        await expect(form.locator("textarea")).not_to_be_editable()
        await expect(form.locator("[name=white]")).not_to_be_editable()
        await expect(form.locator("select")).to_be_disabled()
    await expect(form).to_be_hidden()
    assert runtime.store.get(1)["notes"] == "Saved after retry"


async def check(browser, engine, case):
    with tempfile.TemporaryDirectory() as tmp, dummy_server(Path(tmp), engine) as (url, rt):
        example(rt.store)
        errors = []
        context = await browser.new_context()
        try:
            await context.route(
                "**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort()
            )
            context.on("weberror", lambda event: errors.append(str(event.error)))
            context.set_default_timeout(9000)
            page = await context.new_page()
            async with asyncio.timeout(40):
                await open_trial(page, url)
                await case(page, rt)
            assert not errors, errors
            print("PASS", case.__name__)
        finally:
            await context.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    engine = engine_path(args.engine)
    if not engine:
        parser.error("Use --engine with a trusted Stockfish path")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, channel=args.channel)
        print(args.channel, browser.version)
        try:
            cases = (
                stale_score,
                tab_return,
                slow_game_refresh,
                stalled_evaluation,
                paused_note,
                delayed_save,
            )
            for case in cases:
                await check(browser, engine, case)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
