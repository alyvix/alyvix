# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Take the 50 screenshots that `../session.axs` is made of.

The script drives `page.html` in Chromium the way a test case drives a web application, and saves
one PNG file after each action. It needs the `playwright` package and its Chromium browser, which
are not dependencies of this repository:

    python record.py <folder for the PNG files>

The store is then packed with the example program of the codec crate (see `spec/imgstore.md`).
A browser of another version or other fonts draw other pixels: the fixture is replaced, not
compared, when the pictures are taken again.
"""

import sys
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, ViewportSize, sync_playwright

VIEWPORT: ViewportSize = {"width": 1280, "height": 800}


def actions(page: Page) -> list[Callable[[], object]]:
    """The session: sign in, work on three lists, read a chart, change a setting, sign out."""
    host_rows = page.locator("tr[data-host]")
    service_rows = page.locator("tr[data-service]")
    return [
        lambda: page.click("#name"),
        lambda: page.keyboard.type("monitor"),
        lambda: page.click("#password"),
        lambda: page.keyboard.type("not-a-real-password"),
        lambda: page.hover("#enter"),
        lambda: page.click("#enter"),
        lambda: page.hover("nav >> text=Hosts"),
        lambda: page.click("nav >> text=Hosts"),
        lambda: page.click("#filter"),
        lambda: page.keyboard.type("web"),
        lambda: page.keyboard.type("-0"),
        lambda: page.fill("#filter", ""),
        lambda: page.click("th >> text=Status"),
        lambda: page.click("th >> text=Status"),
        lambda: page.click("th >> text=Name"),
        lambda: host_rows.nth(3).hover(),
        lambda: host_rows.nth(3).locator("td").nth(1).click(),
        lambda: page.click("#drawer >> text=Checks"),
        lambda: page.click("#drawer >> text=History"),
        lambda: page.click("#acknowledge"),
        lambda: page.fill("#comment", "Disk replaced, the check recovers at the next run."),
        lambda: page.check("#notify"),
        lambda: page.click("#confirm"),
        lambda: page.click("#close"),
        lambda: host_rows.nth(1).locator("input").check(),
        lambda: host_rows.nth(2).locator("input").check(),
        lambda: host_rows.nth(5).locator("input").check(),
        lambda: page.click("#all"),
        lambda: page.click("#clear"),
        lambda: page.select_option("#size", "10"),
        lambda: page.click("#next"),
        lambda: page.click("#next"),
        lambda: page.click("#previous"),
        lambda: page.click("nav >> text=Services"),
        lambda: service_rows.nth(2).hover(),
        lambda: page.check("#problems"),
        lambda: page.uncheck("#problems"),
        lambda: service_rows.nth(2).click(),
        lambda: service_rows.nth(4).click(),
        lambda: service_rows.nth(2).click(),
        lambda: page.click("nav >> text=Reports"),
        lambda: page.click("text=7 days"),
        lambda: page.click("text=30 days"),
        lambda: page.hover("#chart", position={"x": 394, "y": 300}),
        lambda: page.click("#user"),
        lambda: page.click("text=Settings"),
        lambda: page.locator("[data-switch]").nth(1).check(),
        lambda: page.click("#user"),
        lambda: page.click("#leave"),
    ]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport=VIEWPORT)
        page.goto((Path(__file__).parent / "page.html").as_uri())
        steps: list[Callable[[], object]] = [lambda: None, *actions(page)]
        for number, step in enumerate(steps):
            step()
            page.screenshot(path=folder / f"{number:02}.png", animations="disabled")
        browser.close()
    print(f"{len(steps)} screenshots in {folder}")


if __name__ == "__main__":
    main()
