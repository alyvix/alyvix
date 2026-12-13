// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch({
    headless: false
  });
  const context = await browser.newContext({
    colorScheme: 'dark',
    viewport: {
      height: 720,
      width: 1280
    }
  });
  const page = await context.newPage();
  await page.goto('https://shop.example.com/');
  await page.getByRole('link', { name: 'Sign in' }).click();
  await page.getByLabel('Email').fill('bob@example.com');
  await page.getByLabel('Email').press('Tab');
  await page.getByLabel('Password').fill('not-a-real-password');
  await page.getByRole('button', { name: 'Sign in' }).click();
  // await expect(page.getByRole('heading', { name: 'Welcome, Bob' })).toBeVisible();
  await page.getByRole('checkbox', { name: 'In stock' }).check();
  await page.getByLabel('Sort by').selectOption('price');
  const page1Promise = page.waitForEvent('popup');
  await page.getByRole('link', { name: 'Shipping terms' }).click();
  const page1 = await page1Promise;
  await page1.close();
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('link', { name: 'Invoice' }).click();
  const download = await downloadPromise;
  page.once('dialog', dialog => {
    console.log(`Dialog message: ${dialog.message()}`);
    dialog.dismiss().catch(() => {});
  });
  await page.getByRole('button', { name: 'Empty cart' }).click();
  await page.getByText('Desk lamp').click({
    button: 'right'
  });

  // ---------------------
  await context.close();
  await browser.close();
})();
