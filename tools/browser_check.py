"""Offline browser acceptance using synthetic serial input and a disposable archive."""

import argparse
import hashlib
import socket
import tempfile
import threading
import time
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import chess
import uvicorn
from playwright.sync_api import expect, sync_playwright

from dgtledger.backup import snapshot, verify
from dgtledger.notation import parse_pgn
from dgtledger.reconcile import cells_for
from dgtledger.runtime import Runtime, engine_path
from dgtledger.store import Store
from dgtledger.web import create_app


def dump(board):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells_for(board))


@contextmanager
def dummy_server(folder, engine):
    entered = threading.Event()

    def fake_reader(port, on_data, on_status, stop, **_kw):
        assert port == "DEMO"
        assert _kw["selection"] == "demo-choice"
        on_status("connected", "Disposable USB fixture")
        if stop.wait(0.62):
            return
        on_data(dump(chess.Board()))
        entered.set()
        stop.wait(120)
        on_status("stopped", "Stopped")

    test_ports = [
        {
            "device": "DEMO",
            "selection": "demo-choice",
            "description": "USB board simulator",
            "vid": 123,
            "pid": 456,
            "hint": True,
        }
    ]
    with (
        socket.socket() as sock,
        closing(Store(folder / "game.db")) as store,
        patch("dgtledger.web.ports", return_value=test_ports),
        patch("dgtledger.runtime.ports", return_value=test_ports),
        patch("dgtledger.runtime.run_serial", fake_reader),
    ):
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        rt = Runtime(store, engine=engine)
        server = uvicorn.Server(uvicorn.Config(create_app(rt), log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline:
                    raise TimeoutError("Dashboard did not start")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{port}/", rt
        finally:
            server.should_exit = True
            thread.join(timeout=16)
            assert not thread.is_alive()


def check(args):
    engine = engine_path() if args.engine else None
    if args.engine and not engine:
        raise ValueError("Install Stockfish to include the engine step")
    with (
        tempfile.TemporaryDirectory(prefix="dgt-browser-") as tmp,
        dummy_server(Path(tmp), engine) as (url, rt),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, accept_downloads=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "response",
            lambda res: errors.append((res.url, res.status)) if res.status >= 400 else None,
        )
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
        page.set_default_timeout(8500)
        page.goto(url)

        def snap(name):
            page.wait_for_function(
                "Array.from(document.images).every(img => img.complete && img.naturalWidth)"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            if args.out:
                args.out.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=args.out / (name + ".png"), full_page=True)

        def click(act):
            page.locator(f'[data-action="{act}"]:visible').first.click()

        def square(name):
            return page.locator(f'button.sq[data-index="{name}"]')

        def heading(title):
            expect(page.locator("h1")).to_contain_text(title, timeout=9000)

        heading("Connect your board")
        # An engine can rediscover a forced mate in an already lost endgame.
        # Keep earlier costly choices in the three practice slots.
        ranked = page.evaluate("""() => {
            const dips = [0, 11.1, 29.8, 69.5, 0, 0, 0, 0, 0, 0];
            const game = {
                moves: dips.slice(1).map(() => 'played'),
                positions: dips.map((_, i) => ({fen: 'board ' + (i % 2 ? 'b' : 'w')})),
                analysis: {positions: dips.map((swing, i) => ({
                    swing, mate: [5, 7, 9].includes(i) ? -3 : null, best: 'alternative'
                }))}
            };
            return highlights(game).map(turn => turn.index);
        }""")
        assert ranked == [3, 2, 1]
        snap("home")
        page.set_viewport_size({"width": 390, "height": 844})
        snap("phone")
        page.set_viewport_size({"width": 1366, "height": 768})
        snap("laptop")
        click("example")
        heading("White vs Black")
        expect(page.locator(".move-row .on")).to_contain_text("Nxe5")
        page.locator('a[href^="#readings/"]').click()
        heading("Board readings")
        expect(page.locator("#sensor-review")).to_contain_text("Simulated example")
        expect(page.locator("#reading")).to_contain_text("Recorded Nxe5")
        assert page.locator("#sensor-review time").count() == 0
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#reading")).to_contain_text("placed on e5")
        snap("example-readings")
        page.locator('#sensor-review a[href="#game/1"]').click()
        expect(page.locator(".move-row .on")).to_contain_text("Nxe5")
        page.keyboard.press("ArrowRight")
        expect(page.locator(".move-row .on")).to_contain_text("Bxd1")
        click("flip")
        snap("sample")
        click("analysis")
        if engine:
            click("quick")
            expect(page.locator(".evaluation")).to_be_visible(timeout=35000)
            snap("review")
            page.set_viewport_size({"width": 390, "height": 844})
            snap("phone-review")
            page.set_viewport_size({"width": 1440, "height": 960})
            with page.expect_download() as download:
                click("annotated")
            annotated = Path(download.value.path()).read_text(encoding="utf-8")
            assert "[%eval" in annotated and len(parse_pgn(annotated)[0]["moves"]) == 13
            original = rt.store.get(1)
            review = rt.store.analysis(1)
            # Score loss and PV can vary with search time. Check the first
            # playable turning point against the stored score, not a fixed ply.
            ranks = page.locator(".turns:not(.saved) [data-ply]").evaluate_all(
                "rows => rows.map(row => Number(row.dataset.ply))"
            )
            points = review["positions"]
            swings = [points[i]["swing"] or 0 for i in ranks]
            assert swings and swings == sorted(swings, reverse=True)
            fork = next(
                i - 1
                for i in ranks
                if points[i - 1]["best"] and points[i - 1]["best"] != original["moves"][i - 1]
            )
            first = points[fork]
            played = original["moves"][fork]
            side = "Black" if fork % 2 else "White"
            click("practice")
            expect(page.locator(".practice h1")).to_have_text("What would you play?")
            expect(page.locator(".board")).to_have_attribute(
                "aria-label", f"Chessboard, {side} at bottom"
            )
            expect(page.locator(".practice")).not_to_contain_text(first["line"][0])
            expect(page.locator(".arrows, .chart, .evaluation")).to_have_count(0)
            snap("practice")
            square(played[:2]).click()
            square(played[2:]).click()
            expect(page.locator(".practice [role=status]")).to_contain_text(
                "repeated the game move"
            )
            expect(page.locator(".practice")).to_contain_text(first["line"][0])
            click("practice-retry")
            expect(page.locator(".practice h1")).to_have_text("What would you play?")
            square(first["best"][:2]).click()
            square(first["best"][2:]).click()
            expect(page.locator(".practice [role=status]")).to_contain_text("matches this review")
            snap("practice-feedback")
            if page.locator('[data-action="practice-next"]').count():
                click("practice-next")
                expect(page.locator(".practice h1")).to_have_text("What would you play?")
                click("practice-reveal")
                expect(page.locator(".practice [role=status]")).to_contain_text("suggestion")
            page.keyboard.press("Escape")
            expect(page.locator(".evaluation")).to_be_visible()
            expect(page.locator(".controls output")).to_have_text("10 / 13")
            assert rt.store.get(1) == original and rt.store.analysis(1) == review
        click("moves")
        page.keyboard.press("Home")
        expect(page.locator("output")).to_contain_text("0 / 13")
        click("note")
        page.locator('[name="text"]').fill("Study the first move")
        page.locator('[name="starred"]').check()
        page.locator("dialog [type=submit]").click()
        expect(page.locator(".saved")).to_contain_text("Starting position")
        original = rt.store.get(1)
        original_analysis = rt.store.analysis(1)
        click("try")
        expect(page.locator("button.sq")).to_have_count(64)
        square("e2").click()
        expect(page.locator(".board .target")).to_have_count(2)
        page.keyboard.press("ArrowDown")  # The sample was flipped above.
        page.keyboard.press("ArrowDown")
        expect(square("e4")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator(".trial .variation")).to_contain_text("1. e4")
        square("c7").click()
        square("c5").click()
        expect(page.locator(".trial .variation")).to_contain_text("1. e4 c5")
        expect(page.locator(".shell aside")).to_contain_text("Sicilian")
        click("branch-prev")
        expect(page.locator("output")).to_have_text("1 / 2")
        click("branch-next")
        expect(page.locator("output")).to_have_text("2 / 2")
        if engine:
            click("evaluate")
            expect(page.locator(".trial .evaluation")).to_be_visible(timeout=18000)
            expect(page.locator(".trial")).to_contain_text("Stockfish")
            assert rt.store.analysis(1) == original_analysis
        snap("trial")
        assert rt.store.get(1) == original
        click("note-line")
        expect(page.locator("dialog [name=starred]")).to_be_checked()
        page.locator("dialog [type=submit]").click()
        saved_note = page.locator(".notes").filter(has_text="Study the first move")
        expect(saved_note).to_contain_text("Variation · 1. e4 c5")
        expect(page.locator('[data-action="note"]')).to_be_focused()
        updated = rt.store.get(1)
        assert updated["moves"] == original["moves"]
        assert updated["annotations"]["0"]["text"].startswith("Study the first move")
        assert rt.store.analysis(1) == original_analysis
        click("edit")
        page.locator('[name="white"]').fill("Émile")
        page.locator('[name="notes"]').fill("Check move 5 <7> & follow-up")
        page.locator('dialog [type="submit"]').click()
        heading("Émile")
        page.locator("#nav-library").click()
        heading("Your games")
        click("import")
        page.locator('input[type="file"]').set_input_files(
            {
                "name": "one.pgn",
                "mimeType": "text/plain",
                "buffer": b'[White "Libby"]\n[Black "Amal"]\n\n1. f3 e5 2. g4 Qh4# 0-1',
            }
        )
        page.locator('dialog [type="submit"]').click()
        heading("Libby")
        click("export")
        with page.expect_download() as download:
            page.locator('dialog [data-mode="plain"]').click()
        assert (
            parse_pgn(Path(download.value.path()).read_text(encoding="utf-8"))[0]["result"] == "0-1"
        )
        page.locator("#nav-library").click()
        expect(page.locator(".game-card")).to_have_count(2)
        snap("library")
        page.locator("#nav-board").click()
        heading("Connect your board")
        page.locator("#port").select_option("DEMO")

        # Keep the same COM number but simulate a different device at refresh.
        def swapped_port(route):
            rows = route.fetch().json()
            rows[0]["selection"] = "different-device"
            route.fulfill(json=rows)

        page.route("**/api/ports", swapped_port)
        click("refresh")
        expect(page.locator("#port")).to_have_value("")
        expect(page.locator('[data-action="connect"]')).to_be_disabled()
        page.unroute("**/api/ports", swapped_port)
        click("refresh")
        expect(page.locator("#port option").last).to_have_attribute("data-selection", "demo-choice")
        page.locator("#port").select_option("DEMO")
        click("connect")
        heading("Ready to play")
        b = chess.Board()
        for san in ("e4", "e5", "Nf3", "Nc6"):
            b.push_san(san)
            rt.rec.feed(dump(b))
            page.wait_for_timeout(550)
        heading("Recording")
        expect(page.locator("#moves")).to_contain_text("Nc6")
        snap("live")
        b.push_san("Bb5")
        b.push_san("a6")
        rt.rec.feed(dump(b))
        heading("Check board")
        click("repair")
        expect(page.locator("dialog")).to_contain_text("Bb5 a6")
        snap("correction")
        page.locator("dialog button[data-action=option]").filter(has_text="Bb5 a6").first.click()
        page.locator('dialog [type="submit"]').click()
        heading("Recording")
        expect(page.locator("#moves")).to_contain_text("a6")
        click("finish")
        page.locator('dialog [type="submit"]').click()
        expect(page.locator("dialog [name=result]")).to_have_value("")
        expect(page.locator("dialog [name=result]")).to_be_visible()
        page.locator("dialog [name=result]").select_option("1/2-1/2")
        page.locator('dialog [type="submit"]').click()
        heading("White vs Black")
        assert rt.store.get(3)["moves"] == [m.uci() for m in b.move_stack]
        page.locator('a[href^="#readings/"]').click()
        heading("Board readings")
        expect(page.locator("#reading")).to_contain_text("a6")
        expect(page.locator("#sensor-layout img")).to_have_count(32)
        snap("readings")
        page.keyboard.press("Home")
        expect(page.locator("#step-counter")).to_contain_text("1 /")
        page.locator('[data-control="issue"]').click()
        expect(page.locator(".reading-list .concern[aria-current=step]")).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 568})
        page.locator('[data-control="flip"]').click()
        expect(page.locator("#sensor-layout .board")).to_have_attribute(
            "aria-label", "Chessboard, Black at bottom"
        )
        snap("phone-readings")
        # An already loaded reading remains usable through a temporary SSH outage.
        page.route("**/api/state", lambda request: request.abort())
        expect(page.locator("#top-status")).to_have_text("Offline")
        page.locator('[data-control="first"]').click()
        page.locator('[data-control="next"]').click()
        expect(page.locator("#step-counter")).to_contain_text("2 /")
        page.unroute("**/api/state")
        expect(page.locator("#alert")).to_be_hidden()
        with page.expect_response(lambda response: response.url.endswith("/api/state")):
            pass
        expect(page.locator("#step-counter")).to_contain_text("2 /")
        expect(page.locator("#sensor-layout .board")).to_have_attribute(
            "aria-label", "Chessboard, Black at bottom"
        )
        page.set_viewport_size({"width": 1440, "height": 960})
        page.locator('#sensor-review a[href="#game/3"]').click()
        expect(page.locator("#moves .on")).to_contain_text("a6")
        page.locator("#nav-activity").click()
        heading("Recorder activity")
        expect(page.locator("#archive-space")).to_contain_text("No recorder snapshots")
        # A verified standalone file can also survive an interrupted import.
        sample = snapshot(rt.store.path, Path(tmp) / "fixture.db")
        raw = sample.read_bytes()
        archive = "archives/bridge-" + hashlib.sha256(raw).hexdigest() + ".sqlite3"
        (Path(tmp) / "archives").mkdir()
        (Path(tmp) / archive).write_bytes(raw)
        click("activity")
        expect(page.locator("#archive-space")).to_contain_text("1 recorder snapshot ·")
        snap("activity")
        with page.expect_download() as download:
            click("backup")
        assert verify(Path(download.value.path()))["games"] == 3
        page.set_viewport_size({"width": 320, "height": 568})
        with page.expect_download() as full:
            click("collection")
        target = Path(full.value.path())
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        assert full.value.suggested_filename == f"plykeep-{digest[:12]}.zip"
        expect(page.locator("#backup-status")).to_contain_text(digest)
        with page.expect_download() as checksum:
            click("save-checksum")
        assert checksum.value.suggested_filename == full.value.suggested_filename + ".sha256.txt"
        assert Path(checksum.value.path()).read_text(encoding="ascii").strip() == digest
        with zipfile.ZipFile(target) as package:
            assert package.namelist() == ["ledger.sqlite3", archive]
            assert package.read(archive) == raw
            assert verify(Path(package.extract("ledger.sqlite3", Path(tmp) / "restored"))) == {
                "integrity_check": "ok",
                **rt.store.counts(),
            }
        snap("backup-phone")
        # A result signalled before the first move settles creates and closes
        # the score in one transaction. No browser poll sees an active game.
        rt.rec.feed(dump(chess.Board()))
        page.locator("#nav-board").click()
        heading("Ready to play")
        b = chess.Board()
        b.push_san("Nf3")
        lifted = b.copy()
        lifted.remove_piece_at(chess.E1)
        lifted.remove_piece_at(chess.E8)
        signal = lifted.copy()
        signal.set_piece_at(chess.D4, chess.Piece(chess.KING, chess.WHITE))
        signal.set_piece_at(chess.D5, chess.Piece(chess.KING, chess.BLACK))
        rt.rec.feed(dump(b) + dump(lifted) + dump(signal))
        heading("Checking result")
        assert not rt.rec.game_id
        for _ in range(2):
            page.wait_for_timeout(2550)
            rt.rec.feed(dump(signal))
        expect(page).to_have_url(url + "#game/4")
        heading("White vs Black")
        assert rt.store.get(4)["moves"] == ["g1f3"]
        assert rt.store.get(4)["result"] == "1/2-1/2"
        page.locator("#nav-activity").click()
        heading("Recorder activity")
        # A storage failure leaves a readable service. Keep the database
        # download accessible and retire the old healthy capture controls.
        rt.failure = "Storage error. Restart the recorder."
        expect(page.locator('[data-action="collection"]')).to_have_count(0)
        expect(page.locator('[data-action="backup"]')).to_be_enabled()
        page.locator("#nav-board").click()
        heading("Recording stopped")
        expect(page.locator("main")).to_contain_text("Pause play")
        expect(page.locator("main .board")).to_have_count(0)
        snap("storage-stop")
        print(args.channel, browser.version, rt.store.counts(), "errors", errors)
        assert not errors
        browser.close()


def check_phone(args):
    """Check the optional Windows receiver against one private phone fixture on loopback."""
    import http.client
    import json
    import ssl

    from dgtledger import phone
    from dgtledger.recorder import Recorder

    serve = phone._serve
    host = "192.168.20.43"
    addresses = []
    inbox = port = None

    def local_only(active, address):
        nonlocal inbox, port
        assert address == host
        inbox = active
        server, thread, port = serve(active, "127.0.0.1", 0)
        return server, thread, port

    def post(token, data=b"", expected=200):
        # Trust only this fixture's leaf. The URI uses a literal loopback address.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cadata=inbox.identity._certificate.decode("ascii"))
        headers = {"Authorization": "Bearer " + token}
        path = "/v1/pair"
        if data:
            path = "/v1/archive"
            headers["Content-Type"] = "application/octet-stream"
            headers["X-SHA256"] = hashlib.sha256(data).hexdigest()
        with closing(
            http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=8)
        ) as conn:
            conn.request("POST", path, data, headers)
            with conn.getresponse() as response:
                assert response.status == expected
                return json.loads(response.read())

    with (
        tempfile.TemporaryDirectory(prefix="dgt-phone-browser-") as tmp,
        patch.object(phone, "addresses", return_value=addresses),
        patch.object(phone, "_serve", local_only),
        dummy_server(Path(tmp) / "desktop", None) as (url, rt),
        sync_playwright() as pw,
    ):
        with closing(Store(Path(tmp) / "phone" / "ledger.db")) as mobile:
            recorder = Recorder(mobile)
            board = chess.Board()
            recorder.status("connected", "Synthetic board", now=0)
            for i, move in enumerate((None, "d4", "Nf6")):
                if move:
                    board.push_san(move)
                recorder.feed(dump(board), now=1 + i * 2)
                recorder.tick(now=2 + i * 2)
            recorder.finish(recorder.game_id, "*", recorder.game["revision"])
            data = snapshot(mobile.path, Path(tmp) / "send.db").read_bytes()

        browser = pw.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.set_default_timeout(8500)
        errors = []
        page.on("pageerror", lambda error: errors.append(error.name))
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())

        def action(name):
            return page.locator(f'[data-action="phone-{name}"]')

        def screen(name):
            # Never include an invitation in a screenshot or test output.
            assert not page.locator("#phone-code").count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if args.out:
                args.out.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=args.out / ("sync-" + name + ".png"), full_page=True)

        def start():
            address.select_option(host)
            action("start").click()
            expect(action("invite")).to_be_visible()

        def invite():
            action("invite").click()
            page.wait_for_selector("#phone-code")
            assert page.evaluate("document.querySelector('#phone-code img').naturalWidth > 0")

        page.goto(url)
        page.locator("main a[href='#phone']").click()
        address = page.locator("#phone-address")
        expect(address).to_be_disabled()
        addresses.extend([host, "172.16.20.22"])
        action("refresh").click()
        expect(address).to_be_enabled()
        expect(action("start")).to_be_disabled()
        assert inbox is None
        screen("setup")
        start()
        page.locator("#nav-board").click()
        expect(page.locator("h1")).to_have_text("Waiting for phone")
        expect(page.locator("#top-status")).to_have_text("Receiver on")
        screen("waiting")
        page.locator("#device").click()
        expect(action("invite")).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 568})
        screen("narrow")
        invite()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        before = inbox.code
        action("cancel").click()
        expect(action("invite")).to_be_visible()
        post(before, expected=401)
        with patch.object(phone, "_INVITE_SECONDS", 2):
            invite()
            expect(action("invite")).to_be_visible(timeout=6500)
            assert not page.locator("#phone-code").count()
        page.set_viewport_size({"width": 1366, "height": 768})
        invite()
        token = post(inbox.code)["token"]
        expect(page.locator("h2").first).to_have_text("Pairing complete")
        assert post(token, data)["imported"] == 1
        receipt = page.locator("#phone-receipt")
        expect(receipt).to_contain_text("1 new game", timeout=7500)
        screen("saved")
        receipt.get_by_role("link", name="Game #1").click()
        expect(page.locator("#moves")).to_contain_text("Nf6")
        page.locator('a[href^="#readings/"]').click()
        expect(page.locator("main")).to_contain_text("Recorder snapshot")
        with rt.store.transaction():
            edited = rt.store.get(1)
            edited["notes"] = "Keep the local edit."
            rt.store.save(edited)
        assert post(token, data)["conflicts"] == 1
        page.locator("#nav-activity").click()
        page.locator("main a[href='#phone']").click()
        expect(receipt).to_contain_text("1 differing copy")
        expect(receipt.locator('a[href="#game/1"]')).to_contain_text("notes and bookmarks")
        assert rt.store.get(1)["notes"] == "Keep the local edit."
        page.set_viewport_size({"width": 320, "height": 568})
        receipt.locator("summary").click()
        screen("conflict")
        action("pause").click()
        expect(address).to_be_enabled()
        assert inbox.stopping.is_set()
        start()
        assert post(token, data)["conflicts"] == 1
        action("revoke").click()
        page.get_by_role("button", name="Cancel", exact=True).click()
        expect(action("pause")).to_be_visible()
        action("revoke").click()
        page.locator("dialog button[type=submit]").click()
        expect(address).to_be_enabled()
        start()
        post(token, data, 401)
        assert rt.store.counts()["games"] == 1
        assert not errors, errors
        print(
            args.channel,
            browser.version,
            "phone pairing, upload, conflict, pause and revocation passed",
        )
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--engine", action="store_true")
    parser.add_argument(
        "--phone", action="store_true", help="Test Windows phone sync over loopback"
    )
    options = parser.parse_args()
    if options.phone:
        check_phone(options)
    else:
        check(options)
