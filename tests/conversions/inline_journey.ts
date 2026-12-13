// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

step('Go to the home page', async () => {
  await page.goto('https://shop.example.com/');
});

step('Search a lamp', async () => {
  await page.getByPlaceholder('Search').fill('lamp');
  await page.getByPlaceholder('Search').press('Enter');
  await expect(page.getByRole('listitem').first()).toBeVisible();
});

step('Open the cart', async () => {
  await page.getByRole('link', { name: 'Cart' }).click();
});
