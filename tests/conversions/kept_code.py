# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

import json
from datetime import date

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


def total_of(prices):
    """The sum of prices written as '12.50 EUR'."""
    return sum(float(price.split()[0]) for price in prices)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page()
    page.goto("https://shop.example.com/cart")
    try:
        page.get_by_role("button", name="Accept cookies").click(timeout=2000)
    except PlaywrightTimeoutError:
        print("no cookie banner")
    prices = [cell.inner_text() for cell in page.locator("td.price").all()]
    total = total_of(prices)
    print(f"total {total:.2f}")
    with open(f"cart-{date.today()}.json", "w") as file:
        json.dump({"prices": prices, "total": total}, file)
    page.get_by_role("button", name="Checkout").click()
    browser.close()
