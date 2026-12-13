# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

import re

import pytest
from playwright.sync_api import Page, expect


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args, playwright):
    return {**browser_context_args, "locale": "en-GB", "viewport": {"width": 1280, "height": 720}}


def test_search(page: Page) -> None:
    page.goto("https://shop.example.com/")
    page.get_by_placeholder("Search").fill("lamp")
    page.get_by_placeholder("Search").press("Enter")
    expect(page.get_by_role("listitem")).to_have_count(3)


def test_cart(page: Page) -> None:
    page.goto("https://shop.example.com/cart")
    expect(page).to_have_title(re.compile("Cart"))
    page.get_by_role("button", name="Checkout").click()
    expect(page).to_have_url("https://shop.example.com/checkout")
