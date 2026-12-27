"""Exercise the optional 64-square check through a real browser and a disposable recorder."""

import argparse
import tempfile
import time
from pathlib import Path

import chess
from playwright.sync_api import expect, sync_playwright

from .browser_check import dummy_server, dump


def check(args):
    with (
        tempfile.TemporaryDirectory(prefix="dgt-squares-") as tmp,
        dummy_server(Path(tmp), None) as (url, rt),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=args.channel)
        page = browser.new_page(viewport={"width": 320 if args.rotated else 1280, "height": 780})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
        rec = rt.rec
        rt.device = "DEMO"
        blank = chess.Board.empty()
        expected = bytearray()

        def send(packet):
            expected.extend(packet)
            rec.feed(packet)

        def place(square):
            b = blank.copy()
            i = chess.parse_square(square)
            b.set_piece_at(63 - i if args.rotated else i, chess.Piece.from_symbol("P"))
            send(dump(b))

        def snap(name):
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if args.out:
                args.out.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=args.out / (name + ".png"), full_page=True)

        rec.status("connected", "Synthetic", now=time.monotonic() - 1)
        send(dump(blank))
        page.goto(url)
        page.locator("main a[href='#squares']").click()
        start = page.locator("#scan-start")
        status = page.locator("#scan-prompt")
        count = page.locator(".scan-count")
        start.click()
        expect(status).to_contain_text("on a1")
        # An unconfirmed field, wrong piece and unobserved disconnect cannot count.
        send(bytes([0x8E, 0, 5, 7 if args.rotated else 56, 1]))
        expect(page.locator("#scan-detail")).to_contain_text("Hold")
        wrong = chess.Board.empty()
        wrong.set_piece_at(chess.A1, chess.Piece.from_symbol("p"))
        send(dump(wrong))
        expect(page.locator("#scan-detail")).to_contain_text("only one white pawn")
        expect(count).to_have_text("0 / 64 observed")
        place("a1")
        expect(count).to_have_text("1 / 64 observed")
        page.locator("#scan-skip").click()
        expect(page.locator("#scan-missing")).to_contain_text("b1")
        with rt.store.lock:
            rec.status("disconnected", "Reset")
            rec.status("connected", "Synthetic", now=time.monotonic() - 1)
            send(dump(blank))
        expect(status).to_contain_text("interrupted")
        expect(count).to_have_text("0 / 64 observed")
        start.click()

        started = time.monotonic()
        squares = [
            chess.square_name(chess.square(file, rank))
            for rank in range(8)
            for file in (range(7, -1, -1) if rank % 2 else range(8))
        ]
        for i, coordinate in enumerate(squares):
            expect(status).to_have_text("Place the white pawn on " + coordinate)
            if coordinate == "g8":
                # A browser outage can hide the new placement. The first state
                # after recovery is a baseline, not evidence of another dump.
                page.route("**/api/state", lambda route: route.abort())
                expect(status).to_have_text("Recorder unavailable")
                place(coordinate)
                page.unroute("**/api/state")
                expect(status).to_have_text("Keep the pawn on g8")
                expect(page.locator(".target-square")).to_have_text("Hold on g8")
                expect(count).to_have_text("57 / 64 observed")
            if args.period:
                # Keep Playwright's route handler running while the user would move a piece.
                remaining = started + (i + 1) * args.period - time.monotonic()
                if remaining > 0:
                    page.wait_for_timeout(1000 * remaining)
            place(coordinate)
            try:
                expect(count).to_have_text(f"{i + 1} / 64 observed")
            except AssertionError:
                print("Target", coordinate, page.locator("#scan-detail").inner_text(), errors)
                raise
            if i == 34:
                snap("squares-rotated" if args.rotated else "squares")
        expect(status).to_contain_text("Remove")
        expect(page.locator("#scan-report")).to_be_hidden()
        send(dump(blank))
        expect(status).to_have_text("All 64 squares reported")
        with page.expect_download() as report:
            page.locator("#scan-report").click()
        text = Path(report.value.path()).read_text(encoding="utf-8")
        assert text.splitlines()[-64:] == [s + "  observed" for s in squares]
        assert "Orientation " + ("rotated" if args.rotated else "normal") in text
        assert rt.store.counts()["games"] == 0 and not errors
        assert (
            b"".join(r[0] for r in rt.store.db.execute("SELECT raw FROM chunks ORDER BY id"))
            == expected
        )
        page.locator("main a[href='#board']").click()
        # The last rook may arrive by field update first. Wait for independent
        # verification of the layout even if the next full dump changes no pieces.
        almost = chess.Board()
        almost.remove_piece_at(chess.H1)
        send(dump(almost))
        send(bytes([0x8E, 0, 5, 63, 2]))
        expect(page.locator("main h1")).to_have_text("Checking position")
        expect(page.locator("#device")).not_to_have_class("status good")
        send(dump(chess.Board()))
        expect(page.locator("#top-status")).to_have_text("Ready to play")
        expect(page.locator("main h1")).to_have_text("Ready to play")
        expect(page.locator("main a[href='#squares']")).to_have_count(0)
        page.route("**/api/state", lambda route: route.abort())
        expect(page.locator("main h1")).to_have_text("Recorder unreachable")
        page.unroute("**/api/state")
        send(dump(chess.Board()))
        expect(page.locator("main h1")).to_have_text("Ready to play")
        expect(page.locator("#alert")).to_contain_text("Pause play", timeout=8000)
        expect(page.locator("main h1")).to_have_text("Checking position")
        send(dump(chess.Board()))
        expect(page.locator("main h1")).to_have_text("Ready to play")
        assert not errors
        assert (
            b"".join(r[0] for r in rt.store.db.execute("SELECT raw FROM chunks ORDER BY id"))
            == expected
        )
        browser.close()
        print(
            args.channel,
            "rotated" if args.rotated else "normal",
            "64/64, RX",
            len(expected),
            "bytes, elapsed",
            round(time.monotonic() - started, 1),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--rotated", action="store_true")
    parser.add_argument("--period", type=float, choices=(0, 3), default=0)
    parser.add_argument("--out", type=Path)
    check(parser.parse_args())
