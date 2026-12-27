"""Check note-loss warnings with a disposable ledger and simulated device."""

import argparse
import tempfile
from pathlib import Path

from playwright.sync_api import Error, expect, sync_playwright

from dgtledger.library import example
from tools.browser_check import dummy_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory(prefix="plykeep-note-") as tmp,
        dummy_server(Path(tmp), None) as (url, rt),
    ):
        example(rt.store)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=args.channel, headless=True)
            context = browser.new_context()
            try:
                context.route(
                    "**/*",
                    lambda route: (
                        route.continue_() if route.request.url.startswith(url) else route.abort()
                    ),
                )
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url + "#game/1")
                expect(page.locator('[data-action="note"]:visible').first).to_be_visible()
                page.keyboard.press("Home")
                page.locator('[data-action="note"]:visible').first.click()
                editor = page.locator('dialog form[data-submit="note"]')
                expect(editor).to_be_visible()
                # An unchanged editor should reload without a confirmation.
                page.reload()
                expect(page.locator('[data-action="note"]:visible').first).to_be_visible()
                page.keyboard.press("Home")
                page.locator('[data-action="note"]:visible').first.click()

                # The browser prompt needs a user gesture. Dismissing it must retain the editor.
                def cancel_reload():
                    prompts = []

                    def dismiss(dialog):
                        prompts.append(dialog.type)
                        dialog.dismiss()

                    page.once("dialog", dismiss)
                    try:
                        page.reload(wait_until="commit", timeout=2000)
                    except Error as error:
                        assert prompts == ["beforeunload"], error
                    assert prompts == ["beforeunload"], prompts

                editor.locator('[name="starred"]').check()
                cancel_reload()
                expect(editor.locator('[name="starred"]')).to_be_checked()
                editor.locator('[name="starred"]').uncheck()
                editor.locator("textarea").fill("A thought to preserve")
                cancel_reload()
                expect(editor.locator("textarea")).to_have_value("A thought to preserve")
                # Navigation within the app pauses the draft; it also needs the warning.
                page.evaluate("location.hash = '#library'")
                expect(page.locator("#game-list")).to_be_visible()
                cancel_reload()
                page.evaluate("location.hash = '#game/1'")
                page.locator('[data-action="resume-note"]:visible').first.click()
                expect(editor.locator("textarea")).to_have_value("A thought to preserve")
                editor.locator('[type="submit"]').click()
                expect(editor).to_be_hidden()
                assert rt.store.get(1)["annotations"]["0"]["text"] == "A thought to preserve"
                # A completed save must not cause a leave confirmation.
                page.reload()
                expect(page.locator('[data-action="note"]:visible').first).to_be_visible()
                assert not errors, errors
                print("PASS: active and paused drafts warn; saved note reloads without a warning")
            finally:
                context.close()
                browser.close()


if __name__ == "__main__":
    main()
