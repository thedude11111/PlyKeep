"""Exercise recorder failures that must never leave an old Recording badge on screen.

Loads the actual HTML, JS and images from a local APK into a fresh Chromium profile.
An asset-only ZIP with the same assets/ paths also works for local UI checks.
The message bridge is a test double. Nothing runs on a user phone or home network.
"""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

ORIGIN = "https://appassets.androidplatform.net/"
FORMATS = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}


def check_resets(page):
    """A neutral reset hint must yield to real trouble. Keep each score accessible."""
    page.set_viewport_size({"width": 320, "height": 640})
    page.evaluate(
        """Object.assign(window.sample, {
            game_id: 3, phase: "recording", resetting: true, flags: [], line: ["e4"]
        })"""
    )
    badge = page.locator("#page .pill").first
    expect(badge).to_have_text("Checking reset")
    page.evaluate("window.sample.dump_age = 9")
    expect(badge).to_have_text("Checking connection")
    page.evaluate("Object.assign(window.sample, {dump_age: 0.2, draft: 1})")
    expect(badge).to_have_text("Check the score")
    page.evaluate(
        """Object.assign(window.sample, {
            draft: 0, phase: "attention", issue: {kind: "takeback", squares: ["e2", "e4"]}
        })"""
    )
    expect(badge).to_have_text("Check the board")
    expect(page.get_by_role("button", name="Correct the score")).to_be_visible()
    page.evaluate(
        """() => {
          const start = "rnbqkbnrpppppppp................................PPPPPPPPRNBQKBNR";
          const game = {
            white:"White", black:"Black", date:"2026.12.26", event:"Practice",
            termination:"pieces reset", result:"*", plies:1, flags:[], moves:["e2e4"],
            positions:[{cells:start}, {cells:window.sample.cells, san:"e4", uci:"e2e4"}]
          };
          window.scores = [
            {...game, id:3}, {...game, id:2, flags:["Gap in sensor data"]},
            {...game, id:1, result:"1-0", termination:"manual"}
          ];
          Object.assign(window.sample, {
            phase:"ready", resetting:false, issue:null, last_reset:true, cells:start,
            game_id:null, last_game_id:3, line:[], plies:0, last_move:""
          });
        }"""
    )
    expect(badge).to_have_text("Ready to play")
    expect(page.get_by_text("Board reset. Game #3", exact=False)).to_be_visible()
    page.evaluate(
        """Object.assign(window.sample, {
          phase:"offline", usb:false, devices:[], counts:{games:3}, canReview:true
        })"""
    )
    page.get_by_role("button", name="Saved games", exact=False).click()
    clean = page.locator('[data-do="game-3"]')
    flagged = page.locator('[data-do="game-2"]')
    decided = page.locator('[data-do="game-1"]')
    expect(clean).to_contain_text("Board reset")
    expect(clean).to_contain_text("No result")
    expect(clean).not_to_contain_text("Check score")
    expect(flagged).to_contain_text("Check score")
    expect(flagged).to_contain_text("Board reset")
    expect(decided).to_contain_text("1-0")
    expect(decided).not_to_contain_text("Board reset")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    clean.click()
    expect(page.get_by_text("No result", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Analyse game")).to_be_visible()
    page.get_by_role("button", name="End", exact=True).click()
    expect(page.get_by_text("1. e4", exact=True)).to_be_visible()
    page.locator("#tabs").get_by_role("button", name="Games").click()
    flagged.click()
    expect(page.get_by_text("Gap in sensor data", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Analyse game")).to_have_count(0)


def check_screen_off(page):
    """USB packets, authenticated live replies and archive receipts are independent."""
    settings = page.get_by_role("button", name="Open app info", exact=True)
    expect(settings).to_have_count(0)
    page.evaluate(
        """Object.assign(window.sample, {
           unrestricted: false, liveAge: 4600, version: "test-build",
           screenCheck: {duration: 120000, reads: 40, replies: 3,
             sharing: true, usbGap: 3000, liveGap: 45000, blocked: true, queued: 2, receipts: 1,
             confirmedIn: -1, caughtUpAfter: -1, batterySaver: true, meteredSaver: true}
        })"""
    )
    expect(page.locator("#pcReply")).to_contain_text("4 s ago")
    expect(page.get_by_text("40 · 3 s max gap")).to_be_visible()
    expect(page.get_by_text("3 · 45 s max gap")).to_be_visible()
    expect(page.get_by_text("No matching receipt yet", exact=False)).to_be_visible()
    expect(page.get_by_text("Battery Saver was on", exact=False)).to_be_visible()
    expect(page.get_by_text("Data Saver was on", exact=False)).to_be_visible()
    copy = page.get_by_role("button", name="Copy test summary")
    assert "copyCheck" not in page.evaluate("window.commands")
    copy.click()
    assert page.evaluate("window.commands.at(-1)") == "copyCheck"
    page.evaluate("window.sample.screenCheck.caughtUpAfter = 6200")
    expect(page.get_by_text("6 s after the screen came on", exact=False)).to_be_visible()
    page.evaluate("window.sample.screenCheck.stopped = true")
    expect(page.get_by_text("6 s after recording stopped", exact=False)).to_be_visible()
    expect(page.get_by_text("Android reported a Wi-Fi restriction", exact=False)).to_be_visible()
    expect(page.get_by_text("The live board fell behind", exact=False)).to_be_visible()
    expect(page.get_by_text("USB readings paused", exact=False)).to_have_count(0)
    expect(page.get_by_text("Last archive receipt", exact=False)).to_be_visible()
    assert "batterySettings" not in page.evaluate("window.commands")
    settings.click()
    assert page.evaluate("window.commands.at(-1)") == "batterySettings"
    # Visiting settings does not imply permission or a change.
    expect(page.get_by_text("Try the current settings", exact=False)).to_be_visible()
    page.evaluate("window.sample.restricted = true")
    expect(page.get_by_text("Android is restricting", exact=False)).to_be_visible()
    page.evaluate(
        """Object.assign(window.sample, {unrestricted: true, restricted: false, liveAge: -1, lowStandby: true});
        Object.assign(window.sample.screenCheck, {sharing: false, usbGap: 16000, blocked: true,
                stopped: false, receipts: 2, caughtUpAfter: -1, confirmedIn: 350})"""
    )
    expect(page.get_by_text("Battery use is unrestricted", exact=False)).to_be_visible()
    expect(page.get_by_text("Android is restricting", exact=False)).to_have_count(0)
    expect(page.locator("#pcReply")).to_have_count(0)
    expect(page.get_by_text("Sharing off", exact=True)).to_be_visible()
    expect(page.get_by_text("Archive receipts", exact=True)).to_be_visible()
    expect(page.get_by_text("No matching receipt yet", exact=False)).to_have_count(0)
    expect(page.get_by_text("in <1 s while the screen was off", exact=False)).to_be_visible()
    expect(page.get_by_text("Android reported a Wi-Fi restriction", exact=False)).to_be_visible()
    expect(page.get_by_text("USB readings paused", exact=False)).to_be_visible()
    expect(page.get_by_text("Low Power Standby can pause", exact=False)).to_be_visible()
    expect(page.get_by_text("The live board fell behind", exact=False)).to_have_count(0)
    for width, height in [(320, 640), (412, 891), (890, 412)]:
        page.set_viewport_size({"width": width, "height": height})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    page.evaluate("window.sample.lowStandby = false")
    page.set_viewport_size({"width": 360, "height": 780})


def check(apk: Path, channel="chrome"):
    capture = {
        "phase": "recording",
        "usb": True,
        "link": "connected",
        "battery": 70,
        "availableMB": 200,
        "alerts": True,
        "line": ["e4"],
        "plies": 1,
        "game_id": 1,
        "last_move": "e2e4",
        "dump_age": 0.3,
        "players": {"white": "White", "black": "Black"},
        "cells": "rnbqkbnrpppppppp....................P...........PPPP.PPPRNBQKBNR",
    }
    with ZipFile(apk) as assets, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=True)
        page = browser.new_page(viewport={"width": 412, "height": 891}, is_mobile=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def local_asset(route):
            url = route.request.url
            name = url.removeprefix(ORIGIN)
            if not url.startswith(ORIGIN) or not name.startswith("assets/"):
                return route.abort()
            return route.fulfill(body=assets.read(name), content_type=FORMATS[Path(name).suffix])

        page.route("**/*", local_asset)
        page.add_init_script(
            "window.sample = "
            + json.dumps(capture)
            + """;
            window.commands = [];
            window.finished = [];
            window.Ledger = {
              postMessage(raw) {
                const {op, seq, id} = JSON.parse(raw);
                if (op === 'finish') {
                  const {game_id, result} = JSON.parse(raw);
                  window.finished.push([game_id, result]);
                  this.onmessage({data: JSON.stringify({seq, result: {value: game_id}})});
                  return;
                }
                if (op === 'batterySettings' || op === 'copyCheck') {
                  window.commands.push(op);
                  this.onmessage({data: JSON.stringify({seq, result: {value: null}})});
                  return;
                }
                if (op === 'games' || op === 'game') {
                  const value = op === 'games' ? window.scores : window.scores.find(g => g.id === id);
                  this.onmessage({data: JSON.stringify({seq, result: {value}})});
                  return;
                }
                if (op === 'liveOn' || op === 'liveOff') {
                  window.commands.push(op);
                  if (window.failLive) {
                    this.onmessage({data: JSON.stringify({seq, result: {error: 'Try again'}})});
                    return;
                  }
                  window.sample.sync.liveEnabled = op === 'liveOn';
                  window.sample.sync.liveState = op === 'liveOn' ? 'connecting' : 'off';
                  this.onmessage({data: JSON.stringify({seq, result: {value: null}})});
                  return;
                }
                if (op !== 'state') throw Error('unexpected command ' + op);
                if (window.silent) return;
                this.onmessage({data: JSON.stringify({seq, result: {value: window.sample}})});
              }
            };"""
        )
        page.goto(ORIGIN + "assets/index.html")
        status = page.get_by_text("Recording", exact=True)
        expect(status).to_be_visible()
        expect(page.locator(".board img")).to_have_count(32)
        expect(page.locator(".live-sharing")).to_have_count(0)
        page.evaluate("window.sample.stalled = true")
        expect(page.get_by_role("heading", name="Pause play")).to_be_visible()
        expect(status).to_have_count(0)
        expect(page.get_by_text("1. e4", exact=True)).to_be_visible()
        page.evaluate("window.sample.stalled = false")
        expect(status).to_be_visible()
        page.evaluate("window.silent = true")
        expect(page.get_by_text("Pause play. Waiting", exact=False)).to_be_visible(timeout=6500)
        expect(status).to_have_count(0)
        page.evaluate("window.silent = false")
        expect(status).to_be_visible()
        page.evaluate("window.sample.dump_age = 8")
        expect(page.get_by_text("Checking connection", exact=True)).to_be_visible()
        expect(status).to_have_count(0)
        page.evaluate("window.sample.dump_age = 0.1")
        expect(status).to_be_visible()
        for width, height in [(320, 640), (413, 922), (890, 412)]:
            page.set_viewport_size({"width": width, "height": height})
            expect(page.get_by_role("button", name="Finish game")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.set_viewport_size({"width": 360, "height": 780})
        # Old bridge states still render the archive without offering unsupported commands.
        page.evaluate(
            """window.sample.sync = {
              host: 'Study PC', permission: true, pending: true, busy: false,
              message: 'Archive queued', last: '2026-12-26T12:00:00Z'
            }"""
        )
        page.get_by_role("button", name="Sync", exact=True).click()
        expect(page.get_by_role("heading", name="Saved game archive")).to_be_visible()
        expect(page.get_by_role("switch", name="Share live board")).to_have_count(0)
        expect(page.get_by_text("Last archive receipt", exact=False)).to_be_visible()
        page.get_by_role("button", name="Board", exact=True).click()
        page.evaluate("Object.assign(window.sample.sync, {liveEnabled: true, liveState: 'live'})")
        expect(page.locator(".live-sharing")).to_contain_text("Live on PC")
        expect(status).to_be_visible()
        for width, height in [(320, 640), (413, 922), (890, 412)]:
            page.set_viewport_size({"width": width, "height": height})
            expect(page.get_by_role("button", name="Finish game")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.set_viewport_size({"width": 360, "height": 780})
        page.locator(".live-sharing").get_by_role("button", name="Sync", exact=True).click()
        toggle = page.get_by_role("switch", name="Share live board")
        expect(toggle).to_be_checked()
        expect(page.get_by_text("Queued", exact=True)).to_be_visible()
        expect(page.get_by_text("Live on PC", exact=True)).to_be_visible()
        toggle.click()
        expect(toggle).not_to_be_checked()
        expect(page.get_by_text("Live sharing paused", exact=True)).to_be_visible()
        toggle.click()
        expect(toggle).to_be_checked()
        expect(page.get_by_text("Connecting to PC", exact=True)).to_be_visible()
        assert page.evaluate("window.commands") == ["liveOff", "liveOn"]
        page.evaluate("window.failLive = true")
        toggle.click()
        expect(page.get_by_role("status")).to_have_text("Try again")
        expect(toggle).to_be_checked()
        expect(toggle).to_be_enabled()
        page.evaluate("window.failLive = false")
        for live_state, label in {
            "idle": "Live board ready",
            "offline": "Waiting for PC",
            "busy": "PC busy",
            "upgrade": "Update PC receiver",
            "pair": "Pair your PC",
            "permission": "Allow local access",
            "off": "Live sharing paused",
        }.items():
            page.evaluate("value => window.sample.sync.liveState = value", live_state)
            expect(page.get_by_text(label, exact=True)).to_be_visible()
        page.evaluate("window.sample.sync.permission = false")
        page.get_by_role("button", name="Allow live board access", exact=True).click()
        assert page.evaluate("window.commands.at(-1)") == "liveOn"
        check_screen_off(page)
        page.get_by_role("button", name="Recorder information", exact=True).click()
        page.get_by_role("button", name="Open-source licences").click()
        for title, phrase in (
            ("PlyKeep", "PlyKeep contributors"),
            ("GNU GPL version 3", "GNU GENERAL PUBLIC LICENSE"),
            ("Stockfish.js and network", "nn-61e7af4bb97d"),
            ("python-chess", "GNU GENERAL PUBLIC LICENSE"),
            ("Android libraries", "Chaquopy 17.2.0"),
        ):
            entry = page.locator("details").filter(has=page.get_by_text(title, exact=True))
            entry.locator("summary").click()
            expect(entry.locator("pre")).to_contain_text(phrase)
            entry.locator("summary").click()
        page.get_by_role("button", name="Close", exact=True).click()
        for width, height in [(320, 640), (413, 922), (890, 412)]:
            page.set_viewport_size({"width": width, "height": height})
            expect(toggle).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.set_viewport_size({"width": 360, "height": 780})
        page.get_by_role("button", name="Board", exact=True).click()
        for i, value in enumerate(("1/2-1/2", "*", "1-0", "0-1")):
            page.get_by_role("button", name="Finish game").click()
            result = page.get_by_role("combobox", name="Result")
            save = page.get_by_role("button", name="Save game", exact=True)
            expect(result).to_have_value("")
            save.click()
            expect(result).to_be_visible()
            assert page.evaluate("window.finished.length") == i
            result.select_option(value)
            save.click()
            expect(result).not_to_be_visible()
            assert page.evaluate("window.finished.at(-1)") == [1, value]
        page.evaluate(
            """Object.assign(window.sample, {
                game_id: null, phase: "saved", last_game_id: 1, saved_result: "1-0", line: []
            })"""
        )
        expect(page.get_by_text("Game saved", exact=True)).to_be_in_viewport()
        expect(page.get_by_text("Game #1 · 1-0. Disconnect", exact=False)).to_be_in_viewport()
        expect(page.get_by_role("button", name="Finish game")).to_have_count(0)
        page.evaluate("window.sample.phase = 'setup'")
        expect(page.get_by_text("Check the position", exact=True)).to_be_visible()
        expect(page.get_by_text("Game saved", exact=True)).to_have_count(0)
        check_resets(page)
        assert not errors, errors
        print(
            channel,
            browser.version,
            "stall, silent bridge, stale board, live states, screen-off checks, archive, finish and reset passed",
        )
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    check(args.apk, args.channel)
