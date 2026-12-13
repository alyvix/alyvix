# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

import asyncio
import re
from playwright.async_api import Playwright, async_playwright, expect


async def run(playwright: Playwright) -> None:
    browser = await playwright.firefox.launch(headless=False)
    context = await browser.new_context(locale="de-DE", viewport={"width":1280,"height":720})
    page = await context.new_page()
    await page.goto("https://shop.example.com/")
    await page.get_by_role("link", name="Help").click()
    async with page.expect_popup() as page1_info:
        await page.get_by_role("link", name="Chat with us").click()
    page1 = await page1_info.value
    await page1.get_by_placeholder("Message").fill("hello")
    await page1.get_by_placeholder("Message").press("Enter")
    await expect(page1.get_by_text("We will answer soon")).to_be_visible()
    await page1.close()
    await expect(page.get_by_role("heading")).to_have_text(re.compile("Help"))
    async with page.expect_download() as download1_info:
        await page.get_by_role("link", name="Manual (PDF)").click()
    download1 = await download1_info.value
    await page.get_by_role("link", name="Home").click()

    # ---------------------
    await context.close()
    await browser.close()


async def main() -> None:
    async with async_playwright() as playwright:
        await run(playwright)


asyncio.run(main())
