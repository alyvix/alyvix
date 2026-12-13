# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

import re
from playwright.sync_api import Playwright, sync_playwright, expect


def run(playwright: Playwright) -> None:
    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()
    page.goto("https://shop.example.com/")
    page.get_by_role("link", name="Sign in").click()
    page.get_by_label("Email").click()
    page.get_by_label("Email").fill("bob@example.com")
    page.get_by_label("Email").press("Tab")
    page.get_by_label("Password").fill("not-a-real-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Welcome, Bob")).to_be_visible()
    page.get_by_placeholder("Search").fill("lamp")
    page.get_by_placeholder("Search").press("Enter")
    page.get_by_role("checkbox", name="In stock").check()
    page.get_by_label("Sort by").select_option("price")
    expect(page.get_by_test_id("results")).to_contain_text("lamp")
    page.get_by_role("row", name="Desk lamp 24.90").get_by_role("button").click()
    page.locator("#quantity").dblclick()
    page.get_by_text("Add to cart").click(modifiers=["Shift"])
    page.get_by_title("Cart").hover()
    with page.expect_popup() as page1_info:
        page.get_by_role("link", name="Shipping terms").click()
    page1 = page1_info.value
    expect(page1.locator("h1")).to_have_text("Shipping")
    page1.close()
    with page.expect_download() as download_info:
        page.get_by_role("link", name="Invoice").click()
    download = download_info.value
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_role("button", name="Empty cart").click()
    page.get_by_label("Newsletter").uncheck()
    expect(page.get_by_label("Newsletter")).not_to_be_checked()
    page.get_by_label("Photo").set_input_files("photo.png")
    expect(page.get_by_label("Note")).to_be_empty()
    expect(page.get_by_label("Coupon")).to_have_value("SPRING")
    expect(page.get_by_role("navigation")).to_match_aria_snapshot("- link \"Home\"")
    page.get_by_role("link", name=re.compile("^Log out", re.IGNORECASE)).click()

    # ---------------------
    context.close()
    browser.close()


with sync_playwright() as playwright:
    run(playwright)
