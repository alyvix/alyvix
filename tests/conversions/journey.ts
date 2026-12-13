// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

import { journey, step, monitor, expect, before, after } from '@elastic/synthetics';

journey('Shop checkout', ({ page, params }) => {
  monitor.use({
    id: 'shop-checkout',
    schedule: 10,
    locations: ['europe-west1'],
  });

  before(async () => {
    console.log(`checking ${params.url}`);
  });

  step('open the shop', async () => {
    await page.goto(params.url);
    await expect(page).toHaveTitle(/Shop/);
  });

  step('sign in', async () => {
    await page.getByLabel('Email').fill(params.user);
    await page.getByLabel('Password').fill(params.password);
    await page.getByRole('button', { name: 'Sign in' }).click();
  });

  step('check the cart', async () => {
    await page.getByRole('link', { name: 'Cart' }).click();
    const rows = await page.locator('tr.item').count();
    expect(rows).toBeGreaterThan(0);
  });

  after(async () => {
    await page.getByRole('link', { name: 'Log out' }).click();
  });
});
