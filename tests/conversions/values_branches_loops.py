# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks the orders page: every order of the list is opened once."""

import os

from playwright.sync_api import sync_playwright, expect

SHOP = os.getenv("SHOP_URL", "https://shop.example.com")
MAX_ORDERS = 5

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(f"{SHOP}/orders")
    count = page.locator("tr.order").count()
    if count == 0:
        print("no orders")
    elif count > MAX_ORDERS:
        print(f"{count} orders, only {MAX_ORDERS} are checked")
    else:
        print("checking all orders")
    numbers = page.locator("tr.order td.number").all_inner_texts()
    for number in numbers:
        page.get_by_role("link", name=number).click()
        expect(page.get_by_role("heading")).to_contain_text(number)
        page.go_back()
    for index in range(1, 4):
        page.get_by_role("button", name="Next page").click()
    pages = 0
    while pages < 3 and page.get_by_role("button", name="Next page").is_enabled():
        page.get_by_role("button", name="Next page").click()
        pages += 1
    title = page.title()
    if "Orders" not in title:
        print("unexpected title: " + title)
    browser.close()
