# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build the input of the public golden corpus.

It opens the pages of `pages/` in the headless browser of the development environment, at
1280 x 800 with a scaling of 100 %, and writes into the corpus folder:

- `screens/`: one screenshot for each page and for each changed state of a page;
- `definitions.json`: what to look for, in the object format of Alyvix 4, each definition with
  the name of the screenshot it was drawn on. The boxes are the places of the page elements
  that carry a `data-g` attribute.

The expected results are not written here: `alyvix4_golden.py` asks the Alyvix 4 engine.

A screenshot depends on the fonts and on the browser of the machine that takes it. The
screenshots in the repository are the corpus: build it again only to change it, and then write
the expected results again too.

Usage: python tools/golden/build_corpus.py tools/golden/corpus
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, sync_playwright

RESOLUTION = "1280*800@100"
WIDTH, HEIGHT = 1280, 800
PAGES = Path(__file__).resolve().parent / "pages"

Box = tuple[int, int, int, int]  # x, y, width, height on the definition screenshot
Groups = list[dict[str, Any]]

# The state of the dashboard when something is wrong.
ALERT_STATE = """
() => {
  const set = (name, text, change) => {
    const element = document.querySelector(`[data-g="${name}"]`);
    element.textContent = text;
    change(element);
  };
  set("alerts_number", "3", (e) => { e.style.color = "#c62828"; });
  set("badge_row2", "DOWN", (e) => { e.className = "badge bad"; });
  set("badge_row4", "OK", (e) => { e.className = "badge ok"; });
}
"""

# A dialog over the list of hosts.
DIALOG = """
() => {
  document.body.insertAdjacentHTML("beforeend", `
    <div style="position:absolute; left:0; top:0; width:1280px; height:800px;
                background:rgba(27,42,65,0.55)"></div>
    <div class="card" data-g="dialog" style="left:400px; top:260px; width:480px; height:220px">
      <div class="text" data-g="dialog_title"
           style="left:28px; top:24px; font-size:20px; line-height:26px; font-weight:bold"
           >Remove this host?</div>
      <div class="text" data-g="dialog_message" style="left:28px; top:72px"
           >The history of db-replica.orchard.example is kept for 90 days.</div>
      <div class="button danger" data-g="dialog_remove"
           style="left:28px; top:152px; width:160px">Remove</div>
      <div class="button plain" data-g="dialog_keep"
           style="left:204px; top:152px; width:160px">Keep the host</div>
    </div>`);
}
"""

# Screenshot name, page file, script that changes the page before the screenshot.
SCREENS: list[tuple[str, str, str | None]] = [
    ("login", "login.html", None),
    ("dashboard", "dashboard.html", None),
    ("dashboard_alert", "dashboard.html", ALERT_STATE),
    ("list", "list.html", None),
    ("list_dialog", "list.html", DIALOG),
    ("form", "form.html", None),
]

BOXES = """
() => Object.fromEntries([...document.querySelectorAll("[data-g]")].map((element) => {
  const box = element.getBoundingClientRect();
  return [element.dataset.g, [box.left, box.top, box.width, box.height].map(Math.round)];
}))
"""

NO_INTERACTION = {
    "keyboard": {"delays_ms": 100, "durations_ms": 100, "string": ""},
    "mouse": {"features": None, "type": "none"},
}
LIMITS = {
    "unlimited_left": False,
    "unlimited_up": False,
    "unlimited_right": False,
    "unlimited_down": False,
}
ROI_MARGIN = 7


def image(likelihood: float = 0.9, colors: bool = True) -> dict[str, Any]:
    return {"type": "image", "features": {"colors": colors, "likelihood": likelihood}}


def rectangle(box: Box, tolerance: int = 6) -> dict[str, Any]:
    """A rectangle about as large as `box`."""
    _, _, width, height = box
    return {
        "type": "rectangle",
        "features": {
            "width": {"min": width - tolerance, "max": width + tolerance},
            "height": {"min": height - tolerance, "max": height + tolerance},
        },
    }


def text_regex(pattern: str) -> dict[str, Any]:
    features = {"type": "detect", "detection": "regex", "regexp": pattern}
    return {"type": "text", "features": features}


def text_number() -> dict[str, Any]:
    features = {"type": "detect", "detection": "number", "logic": "more_than_zero"}
    return {"type": "text", "features": features}


def text_scrape() -> dict[str, Any]:
    return {"type": "text", "features": {"type": "map", "map": "None"}}


def grown(box: Box, margin: int) -> Box:
    """`box` with `margin` pixels more on every side, kept inside the screenshot."""
    x, y, width, height = box
    left, top = max(0, x - margin), max(0, y - margin)
    right, bottom = min(WIDTH, x + width + margin), min(HEIGHT, y + height + margin)
    return (left, top, right - left, bottom - top)


def main(box: Box, detection: dict[str, Any]) -> dict[str, Any]:
    x, y, width, height = box
    return {
        "detection": detection,
        "interactions": NO_INTERACTION,
        "visuals": {
            "roi": {
                "screen_x": x - ROI_MARGIN,
                "screen_y": y - ROI_MARGIN,
                "width": width + 2 * ROI_MARGIN,
                "height": height + 2 * ROI_MARGIN,
                **LIMITS,
            },
            "selection": {
                "roi_dx": ROI_MARGIN,
                "roi_dy": ROI_MARGIN,
                "width": width,
                "height": height,
            },
        },
    }


def sub(
    main_box: Box,
    region: Box,
    detection: dict[str, Any],
    *,
    selection: Box | None = None,
    unlimited: tuple[str, ...] = (),
) -> dict[str, Any]:
    """A sub component searched in `region`. An image sub also needs its `selection`."""
    x, y, width, height = selection or region
    return {
        "detection": detection,
        "interactions": NO_INTERACTION,
        "visuals": {
            "roi": {
                "main_dx": region[0] - main_box[0],
                "main_dy": region[1] - main_box[1],
                "width": region[2],
                "height": region[3],
                **LIMITS,
                **{f"unlimited_{side}": True for side in unlimited},
            },
            "selection": {
                "roi_dx": x - region[0],
                "roi_dy": y - region[1],
                "width": width,
                "height": height,
            },
        },
    }


def group(main_component: dict[str, Any], *subs: dict[str, Any]) -> dict[str, Any]:
    return {"main": main_component, "subs": [*subs, {}, {}, {}, {}][: max(4, len(subs))]}


def groups(*filled: dict[str, Any]) -> Groups:
    """The three groups of an Alyvix 4 object; the ones not given stay empty."""
    empty: dict[str, Any] = {"main": {}, "subs": [{}, {}, {}, {}]}
    return [*filled, empty, empty, empty][:3]


def definitions(boxes: dict[str, dict[str, Box]]) -> list[tuple[str, str, Groups]]:
    """Every definition: its name, the screenshot it is drawn on, its groups."""
    login, board, hosts = boxes["login"], boxes["dashboard"], boxes["list"]
    dialog, form = boxes["list_dialog"], boxes["form"]

    def one(box: Box, detection: dict[str, Any], *subs: dict[str, Any]) -> Groups:
        return groups(group(main(box, detection), *subs))

    def image_sub(anchor: Box, wanted: Box, **features: Any) -> dict[str, Any]:
        return sub(anchor, grown(wanted, 8), image(**features), selection=wanted)

    def rectangle_sub(anchor: Box, wanted: Box, tolerance: int = 6) -> dict[str, Any]:
        return sub(anchor, grown(wanted, 10), rectangle(wanted, tolerance))

    def text(anchor: Box, read: Box, detection: dict[str, Any], **more: Any) -> Groups:
        return one(anchor, image(), sub(anchor, grown(read, 4), detection, **more))

    images: list[tuple[str, str, Groups]] = [
        ("image_logo", "login", one(login["logo"], image())),
        ("image_logo_strict", "login", one(login["logo"], image(0.99))),
        ("image_sign_in", "login", one(login["sign_in"], image())),
        ("image_sign_in_any_colour", "login", one(login["sign_in"], image(0.9, colors=False))),
        ("image_sign_in_loose", "login", one(login["sign_in"], image(0.6, colors=False))),
        ("image_checkbox", "login", one(login["checkbox"], image())),
        ("image_home_icon", "dashboard", one(board["home_icon"], image())),
        ("image_alerts_icon", "dashboard", one(board["alerts_icon"], image())),
        ("image_badge_ok", "dashboard", one(board["badge_ok"], image())),
        ("image_badge_any_colour", "dashboard", one(board["badge_ok"], image(0.7, colors=False))),
        ("image_badge_late", "dashboard", one(board["badge_row4"], image())),
        ("image_alerts_number", "dashboard", one(board["alerts_number"], image())),
        ("image_card_hosts", "dashboard", one(board["card_hosts"], image())),
        ("image_edit", "list", one(hosts["edit_0"], image())),
        ("image_trash", "list", one(hosts["trash_0"], image())),
        ("image_item", "list", one(hosts["item_3"], image())),
        ("image_save", "form", one(form["save"], image())),
        ("image_remove", "form", one(form["remove"], image())),
        ("image_checkbox_off", "form", one(form["checkbox_off"], image())),
        ("image_dialog_keep", "list_dialog", one(dialog["dialog_keep"], image())),
        ("image_close_boxes", "dashboard", one(board["pager_0"], image())),
        (
            "image_logo_with_brand",
            "login",
            one(login["logo"], image(), image_sub(login["logo"], login["brand"])),
        ),
        (
            "image_edit_with_trash",
            "list",
            one(hosts["edit_0"], image(), image_sub(hosts["edit_0"], hosts["trash_0"])),
        ),
        (
            "image_sign_in_with_cancel_and_checkbox",
            "login",
            one(
                login["sign_in"],
                image(),
                image_sub(login["sign_in"], login["cancel"]),
                image_sub(login["sign_in"], login["checkbox"]),
            ),
        ),
        (
            "image_logo_with_search_rectangle",
            "dashboard",
            one(board["logo"], image(), rectangle_sub(board["logo"], board["search"])),
        ),
        (
            "image_three_groups",
            "login",
            groups(
                group(main(login["logo"], image())),
                group(main(login["sign_in"], image())),
                group(main(login["checkbox"], image())),
            ),
        ),
        (
            "image_two_groups_with_subs",
            "dashboard",
            groups(
                group(
                    main(board["home_icon"], image()),
                    image_sub(board["home_icon"], board["hosts_icon"]),
                ),
                group(
                    main(board["refresh"], image()),
                    rectangle_sub(board["refresh"], board["search"]),
                ),
            ),
        ),
    ]

    rectangles: list[tuple[str, str, Groups]] = [
        ("rectangle_login_field", "login", one(login["username"], rectangle(login["username"]))),
        ("rectangle_button", "login", one(login["sign_in"], rectangle(login["sign_in"]))),
        (
            "rectangle_login_card",
            "login",
            one(login["login_card"], rectangle(login["login_card"], 10)),
        ),
        ("rectangle_card", "dashboard", one(board["card_hosts"], rectangle(board["card_hosts"]))),
        (
            "rectangle_card_wide_limits",
            "dashboard",
            one(board["card_hosts"], rectangle(board["card_hosts"], 30)),
        ),
        ("rectangle_menu", "dashboard", one(board["menu"], rectangle(board["menu"], 10))),
        ("rectangle_table", "dashboard", one(board["table"], rectangle(board["table"], 12))),
        ("rectangle_badge", "dashboard", one(board["badge_ok"], rectangle(board["badge_ok"], 4))),
        ("rectangle_search", "dashboard", one(board["search"], rectangle(board["search"]))),
        ("rectangle_icon", "list", one(hosts["edit_0"], rectangle(hosts["edit_0"], 4))),
        ("rectangle_item", "list", one(hosts["item_0"], rectangle(hosts["item_0"], 8))),
        ("rectangle_form_field", "form", one(form["field_0"], rectangle(form["field_0"]))),
        ("rectangle_notes", "form", one(form["notes"], rectangle(form["notes"], 8))),
        ("rectangle_form_card", "form", one(form["form_card"], rectangle(form["form_card"], 12))),
        ("rectangle_dialog", "list_dialog", one(dialog["dialog"], rectangle(dialog["dialog"], 8))),
        (
            "rectangle_close_boxes",
            "dashboard",
            one(board["pager_0"], rectangle(board["pager_0"], 4)),
        ),
        ("rectangle_faint_box", "form", one(form["faint_5"], rectangle(form["faint_5"]))),
        (
            "rectangle_field_with_button_below",
            "login",
            one(
                login["password"],
                rectangle(login["password"]),
                rectangle_sub(login["password"], login["sign_in"]),
            ),
        ),
        (
            "rectangle_card_with_number_image",
            "dashboard",
            one(
                board["card_hosts"],
                rectangle(board["card_hosts"]),
                image_sub(board["card_hosts"], board["hosts_number"]),
            ),
        ),
        (
            "rectangle_dialog_with_two_buttons",
            "list_dialog",
            one(
                dialog["dialog"],
                rectangle(dialog["dialog"], 8),
                rectangle_sub(dialog["dialog"], dialog["dialog_remove"]),
                image_sub(dialog["dialog"], dialog["dialog_keep"]),
            ),
        ),
    ]

    texts: list[tuple[str, str, Groups]] = [
        (
            "text_login_title",
            "login",
            text(login["logo"], login["login_title"], text_regex("Sign in to continue")),
        ),
        (
            "text_version",
            "login",
            text(login["logo"], login["version"], text_regex(r"Version \d+\.\d+\.\d+")),
        ),
        ("text_version_read", "login", text(login["logo"], login["version"], text_scrape())),
        ("text_forgot", "login", text(login["sign_in"], login["forgot"], text_regex("password"))),
        (
            "text_hosts_number",
            "dashboard",
            text(board["home_icon"], board["hosts_number"], text_number()),
        ),
        (
            "text_services_number",
            "dashboard",
            text(board["home_icon"], board["services_number"], text_number()),
        ),
        (
            "text_alerts_number",
            "dashboard",
            text(board["home_icon"], board["alerts_number"], text_number()),
        ),
        (
            "text_time_number",
            "dashboard",
            text(board["home_icon"], board["time_number"], text_number()),
        ),
        (
            "text_table_title",
            "dashboard",
            text(board["home_icon"], board["table_title"], text_regex("Latest checks")),
        ),
        ("text_first_host", "dashboard", text(board["logo"], board["row1_host"], text_scrape())),
        (
            "text_user_unlimited",
            "dashboard",
            text(board["logo"], board["user"], text_regex("Signed in as"), unlimited=("right",)),
        ),
        # The whole screenshot is read: a long text, on which a picture given to Tesseract in
        # another way (colour order, resolution) changes the words.
        (
            "text_whole_screen",
            "dashboard",
            text(
                board["logo"],
                board["user"],
                text_scrape(),
                unlimited=("left", "up", "right", "down"),
            ),
        ),
        (
            "text_menu_unlimited",
            "dashboard",
            text(
                board["home_icon"],
                board["menu_overview"],
                text_regex("Overview"),
                unlimited=("down",),
            ),
        ),
        (
            "text_list_title",
            "list",
            text(hosts["logo"], hosts["list_title"], text_regex("Monitored hosts")),
        ),
        ("text_item_name", "list", text(hosts["edit_0"], hosts["item_name_0"], text_scrape())),
        (
            "text_item_name_replica",
            "list",
            text(hosts["edit_3"], hosts["item_name_3"], text_regex("db-replica")),
        ),
        ("text_form_title", "form", text(form["logo"], form["form_title"], text_regex("Add a"))),
        ("text_address", "form", text(form["save"], form["field_1"], text_scrape())),
        ("text_interval", "form", text(form["save"], form["field_2"], text_number())),
        (
            "text_dialog_message",
            "list_dialog",
            text(
                dialog["dialog_keep"],
                dialog["dialog_message"],
                text_regex(r"kept for \d+ days"),
            ),
        ),
        (
            "text_dialog_title",
            "list_dialog",
            text(dialog["dialog_keep"], dialog["dialog_title"], text_scrape()),
        ),
    ]
    return [*images, *rectangles, *texts]


def shoot(page: Page, corpus: Path) -> dict[str, dict[str, Box]]:
    """Take every screenshot and give the boxes of the marked elements of each."""
    boxes: dict[str, dict[str, Box]] = {}
    for name, file, script in SCREENS:
        page.goto((PAGES / file).as_uri())
        if script is not None:
            page.evaluate(script)
        page.evaluate("() => document.fonts.ready")
        page.screenshot(path=corpus / "screens" / f"{name}.png", animations="disabled")
        found: dict[str, list[int]] = page.evaluate(BOXES)
        boxes[name] = {key: (box[0], box[1], box[2], box[3]) for key, box in found.items()}
    return boxes


def build(corpus: Path) -> None:
    (corpus / "screens").mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(
                viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1
            )
            boxes = shoot(page, corpus)
        finally:
            browser.close()
    document = {
        "resolution": RESOLUTION,
        "definitions": [
            {
                "id": name,
                "origin": "drawn on a page of tools/golden/pages",
                "screen": f"{screen}.png",
                "object": {
                    "components": {"groups": parts},
                    "detection": {"type": "appear", "timeout_s": 10, "break": True},
                    "measure": {"output": True, "thresholds": {}},
                },
            }
            for name, screen, parts in definitions(boxes)
        ],
    }
    (corpus / "definitions.json").write_text(
        json.dumps(document, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"{len(document['definitions'])} definitions, {len(SCREENS)} screenshots")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
