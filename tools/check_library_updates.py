"""Check library paging and keyboard focus during an offline phone import."""

import argparse
import hashlib
import io
import tempfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from dgtledger import backup, transfer
from dgtledger.library import edit_game
from dgtledger.store import Store, new_game
from tools.browser_check import dummy_server


def check(page, url, runtime, folder):
    store = runtime.store
    groups = {
        "reset": {"termination": "pieces reset"},
        "flagged": {"flags": ["Unconfirmed"]},
        "completed": {"result": "1-0"},
    }
    ids = {kind: [] for kind in groups}
    with store.transaction():
        for i in range(205):
            for kind, fields in groups.items():
                game = new_game(
                    "bridge", white=f"Player {i}", event="River", moves=["e2e4"], **fields
                )
                ids[kind].append(store.insert(game)["id"])
        live = store.insert(new_game(event="Forest", moves=["d2d4"]), live=True)

    def links():
        return cards.evaluate_all("cards => cards.map(card => card.hash)")

    page.goto(url + "#library")
    cards = page.locator(".game-card")
    more = page.locator("[data-action=more]")
    # The next live card reuses #board. Focus belongs to the game that just ended.
    expect(cards.first).to_have_attribute("href", "#board")
    cards.first.focus()
    with store.transaction():
        live.update(live=False, result="1-0")
        store.save(live)
        store.insert(new_game(event="Forest", moves=["c2c4"]), live=True)
    expect(cards.nth(1)).to_have_attribute("href", f"#game/{live['id']}")
    expect(cards.nth(1)).to_be_focused()

    page.locator("#search").fill("River")
    for kind, matches in ids.items():
        page.locator("#filter").select_option(kind)
        expected = [f"#game/{ident}" for ident in reversed(matches)]
        expect(cards.first).to_have_attribute("href", expected[0])
        more.click()
        expect(cards).to_have_count(200)
        assert links() == expected[:200], kind

    # The selected match is exactly at the end of the second completed page.
    selected = ids["completed"][-200]
    active = page.locator(f'.game-card[href="#game/{selected}"]')
    active.focus()
    with closing(Store(folder / "phone.sqlite3")) as phone:
        with phone.transaction():
            phone.insert(new_game(white="Arrival", event="River", moves=["c2c4"], result="1/2-1/2"))
        data = backup.snapshot(phone.path, folder / "upload.sqlite3").read_bytes()
    receipt = transfer.receive(
        store, io.BytesIO(data), size=len(data), digest=hashlib.sha256(data).hexdigest()
    )
    (incoming,) = receipt["ids"]
    expected.insert(0, f"#game/{incoming}")
    expect(cards.first).to_contain_text("Arrival")
    expect(active).to_be_focused()
    expect(active).to_be_in_viewport()
    assert links() == expected[:201]

    # An edit from another tab refreshes the same card without loading a third page.
    edit_game(runtime, selected, 0, {"white": "Edited player", "result": "0-1"})
    expect(active).to_contain_text("Edited player")
    expect(active.locator(".result")).to_have_text("0–1")
    expect(active).to_be_focused()
    assert links() == expected[:201]
    more.click()
    expect(more).to_have_count(0)
    assert links() == expected
    active.press("Enter")
    expect(page.locator("h1.summary")).to_contain_text("Edited player")
    expect(page.locator("aside .result")).to_have_text("0–1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory(prefix="plykeep-library-") as tmp,
        dummy_server(Path(tmp) / "desktop", None) as (url, runtime),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        try:
            page = browser.new_page()
            page.route(
                "**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort()
            )
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            check(page, url, runtime, Path(tmp))
            assert not errors, errors
            print("PASS: filtered pages retain the focused game through phone import and edits")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
