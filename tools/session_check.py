"""Run python -m tools.session_check [--channel msedge] with disposable recorders."""

import argparse
import socket
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from dgtledger.library import import_pgn
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app


@contextmanager
def recorders(folder):
    """Swap the recorder behind a single loopback address, like a changed tunnel."""
    with (
        socket.socket() as sock,
        closing(Store(folder / "one.db")) as one,
        closing(Store(folder / "two.db")) as two,
        patch("dgtledger.web.ports", return_value=[]),
        patch("dgtledger.runtime.ports", return_value=[]),
    ):
        import_pgn(one, '[White "Mary"]\r\n[Black "Sue"]\r\n\r\n1. d4 {Très bien} d5 2. c4 e6 *')
        import_pgn(two, '[White "Bobby"]\n[Black "Ian"]\n\n1. e4 e5 2. Nf3 Nc6 *')
        # A review in each store makes the annotated download legal on either recorder.
        for store in (one, two):
            scores = [{"ply": n, "cp": 20, "line": [], "depth": 8} for n in range(5)]
            with store.transaction():
                store.put_analysis(1, {"engine": "Fixture", "seconds": 0.1, "positions": scores})
        sock.bind(("127.0.0.1", 0))
        second = threading.Event()
        # Neither fixture needs a serial reader or a clock thread.
        apps = [create_app(Runtime(store)) for store in (one, two)]

        async def dispatch(scope, receive, send):
            await apps[int(second.is_set())](scope, receive, send)

        server = uvicorn.Server(
            uvicorn.Config(dispatch, lifespan="off", log_level="error", access_log=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise TimeoutError("Disposable server did not start")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/", second, one, two
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


@contextmanager
def first_game(browser, url, second):
    second.clear()
    with closing(browser.new_page()) as page:
        page.set_default_timeout(7000)
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
        page.goto(url + "#game/1")
        expect(page.locator("main h1")).to_contain_text("Mary")
        yield page


def swap_on_request(page, endpoint, second):
    # Switch only after the browser prepared its request. No earlier poll can
    # have seen the second recorder when the user clicked Save or Download.
    def switch(route):
        second.set()
        route.continue_()

    page.route(endpoint, switch, times=1)


def exercise(browser, url, second, one, two, action, after_poll):
    before = one.get(1), two.get(1)
    assert before[0]["revision"] == before[1]["revision"]
    assert before[0]["uid"] != before[1]["uid"]
    endpoint = url + "api/games/1/" + action
    text = "Mary's private note"
    with first_game(browser, url, second) as page:
        button = page.locator(f'main [data-action="{action}"]:visible').first
        editor = page.locator("dialog textarea")
        save = page.locator("dialog [type=submit]")
        button.click()
        editor.fill(text)
        if after_poll:
            second.set()
            expect(page.locator("main h1")).to_contain_text("Bobby")
            expect(page.locator("#form-error")).to_contain_text("Copy any unsaved text")
        else:
            swap_on_request(page, endpoint, second)
        with page.expect_response(endpoint) as reply:
            save.click()
        assert reply.value.status == 409, (action, after_poll, reply.value.status)
        assert reply.value.request.headers.get("x-dgt-session") == one.run
        expect(page.locator("#form-error")).to_contain_text("Copy any unsaved text")
        expect(editor).to_have_value(text)
        assert (one.get(1), two.get(1)) == before
        print(action, "after poll" if after_poll else "before poll", "rejected, both games intact")
        if after_poll and action == "edit":
            # The same tab must still be able to save a fresh edit in the new session.
            page.locator('dialog button[aria-label="Close"]').click()
            button.click()
            expect(editor).to_have_value("")
            editor.fill("Bobby's own note")
            with page.expect_response(endpoint) as fresh:
                save.click()
            assert fresh.value.ok and fresh.value.request.headers.get("x-dgt-session") == two.run
            expect(page.locator("dialog")).to_be_hidden()
            assert one.get(1) == before[0]
            assert two.get(1)["notes"] == "Bobby's own note"
            print("Fresh edit saved only to the intended game")


def export_game(browser, url, second, one, two, variant):
    shortcut = variant == "shortcut"
    mode = "annotated" if shortcut else variant
    endpoint = url + "api/games/1/pgn?mode=" + mode
    with first_game(browser, url, second) as page:
        if shortcut:
            page.locator('main [data-action="analysis"]').first.click()
            trigger = page.locator('main [data-action="annotated"]')
        else:
            page.locator('main [data-action="export"]').first.click()
            trigger = page.locator(f'dialog [data-mode="{mode}"]')
        with page.expect_download() as download:
            trigger.click()
        assert download.value.suggested_filename == f"game-1-{mode}.pgn"
        data = Path(download.value.path()).read_bytes()
        assert b'[White "Mary"]' in data and b"Bobby" not in data
        assert (b"[%eval" in data) == (mode == "annotated")
        if mode == "original":
            assert data == one.get(1)["original"].encode()

        if not shortcut:
            page.locator('main [data-action="export"]').first.click()
        downloads = []
        page.on("download", downloads.append)
        swap_on_request(page, endpoint, second)
        with page.expect_response(endpoint) as reply:
            trigger.click()
        assert reply.value.status == 409
        assert reply.value.request.headers.get("x-dgt-session") == one.run
        expect(page.locator("#toast" if shortcut else "#form-error")).to_contain_text("recorder")
        expect(page.locator("main h1")).to_contain_text(two.get(1)["white"])
        expect(page.locator('dialog [data-action="download-game"]')).to_have_count(0)
        assert not downloads
        print(variant, "PGN downloaded, stale download rejected")


def check(channel):
    with (
        tempfile.TemporaryDirectory(prefix="dgt-session-") as tmp,
        recorders(Path(tmp)) as fixtures,
        sync_playwright() as pw,
        closing(pw.chromium.launch(channel=channel, headless=True)) as browser,
    ):
        print(channel, browser.version)
        for variant in ("plain", "original", "annotated", "shortcut"):
            export_game(browser, *fixtures, variant)
        for after_poll in (False, True):
            for action in ("note", "edit"):
                exercise(browser, *fixtures, action, after_poll)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="chrome")
    check(parser.parse_args().channel)
