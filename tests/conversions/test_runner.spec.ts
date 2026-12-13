// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

import { test, expect } from '@playwright/test';

test.use({
  locale: 'en-US',
  viewport: { width: 1366, height: 768 },
});

test.describe('shop', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('https://shop.example.com/');
    await page.getByRole('button', { name: 'Accept cookies' }).click();
  });

  test.afterEach(async ({ page }) => {
    await page.getByRole('link', { name: 'Log out' }).click();
  });

  test('searches a lamp', async ({ page }) => {
    await test.step('search', async () => {
      await page.getByPlaceholder('Search').fill('lamp');
      await page.getByPlaceholder('Search').press('Enter');
    });
    await test.step('open the first result', async () => {
      await page.getByRole('listitem').first().click();
      await expect(page.getByRole('heading', { level: 1 })).toContainText('lamp');
    });
  });

  test('fills the cart', async ({ page }) => {
    await page.getByRole('button', { name: 'Add to cart' }).click();
    await expect(page.getByTestId('cart-count')).toHaveText('1');
  });

  test.skip('pays with a card', async ({ page }) => {
    await page.getByRole('button', { name: 'Pay' }).click();
  });
});
