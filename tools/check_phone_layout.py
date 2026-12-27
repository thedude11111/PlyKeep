"""Check the recorder's fixed tabs and final controls with enlarged text.

Run python -m tools.check_phone_layout path/to/app.apk with local Chrome.
An asset ZIP with the same assets/ paths works too. Chromium's text adjustment
simulates text enlargement without also scaling the viewport or icons.
"""

import argparse
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

from tools.check_phone_ui import FORMATS, ORIGIN


def check_layout(page, width, height, scale):
    page.set_viewport_size({"width": width, "height": height})
    page.evaluate("s => document.documentElement.style.webkitTextSizeAdjust = s + '%'", scale)
    # A control can pass Playwright's visibility check while covered by fixed tabs.
    page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    tabs = page.locator("#tabs").bounding_box()
    stop = page.get_by_role("button", name="Disconnect", exact=True).bounding_box()
    case = (width, height, scale)
    assert stop["y"] + stop["height"] <= tabs["y"], (case, stop, tabs)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), case
    labels = page.locator('#tabs button, .logo, #battery, .pill, [data-do="stop"]')
    split = labels.evaluate_all("""items => items.flatMap(el => {
        const range = document.createRange();
        return [...el.childNodes].filter(node => {
            if (node.nodeType !== Node.TEXT_NODE || !node.textContent.trim()) return false;
            range.selectNodeContents(node);
            return range.getClientRects().length > 1;
        }).map(node => node.textContent.trim());
    })""")
    assert not split, (case, "split labels", split)


def check(apk, channel="chrome"):
    with ZipFile(apk) as assets, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=True)
        page = browser.new_page(is_mobile=True, has_touch=True, service_workers="block")

        def serve(route):
            url = route.request.url
            if not url.startswith(ORIGIN + "assets/"):
                return route.abort()
            name = url.removeprefix(ORIGIN)
            return route.fulfill(body=assets.read(name), content_type=FORMATS[Path(name).suffix])

        page.route("**/*", serve)
        page.add_init_script("""window.Ledger = {
          postMessage(raw) {
            const {op, seq} = JSON.parse(raw);
            if (op !== 'state') throw Error('Unexpected command ' + op);
            const value = {
              phase: 'recording', usb: true, link: 'connected', dump_age: 0.3,
              battery: 100, alerts: true, players: {white: 'White', black: 'Black'},
              game_id: 1, plies: 1, line: ['e4'], last_move: 'e2e4',
              cells: 'rnbqkbnrpppppppp....................P...........PPPP.PPPRNBQKBNR'
            };
            this.onmessage({data: JSON.stringify({seq, result: {value}})});
          }
        }""")
        page.goto(ORIGIN + "assets/index.html")
        expect(page.locator("#tabs button")).to_have_count(4)
        expect(page.locator(".pill")).to_have_text("Recording")
        for width, height in [(320, 480), (320, 640), (520, 320), (890, 412)]:
            sizes = []
            for scale in (100, 150, 200):
                check_layout(page, width, height, scale)
                sizes.append(
                    page.locator(".pill").evaluate(
                        "el => parseFloat(getComputedStyle(el).fontSize)"
                    )
                )
            assert sizes[0] < sizes[1] < sizes[2], ("Text was not enlarged", sizes)
        print(channel, browser.version, "recorder controls and tabs passed at 100-200% text")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    check(args.apk, args.channel)
