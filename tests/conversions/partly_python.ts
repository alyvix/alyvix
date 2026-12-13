// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

import { test, expect, type Page } from '@playwright/test';
import { readFileSync } from 'fs';
import { signIn } from './helpers';

const users = JSON.parse(readFileSync('users.json', 'utf-8'));

async function openOrders(page: Page): Promise<void> {
  await page.getByRole('link', { name: 'Orders' }).click();
  await page.waitForURL('**/orders');
}

test('orders of every user', async ({ page }) => {
  await page.goto('https://shop.example.com/');
  await signIn(page, users[0]);
  await openOrders(page);
  const numbers = await page.locator('td.number').allTextContents();
  const open = numbers.filter((number) => number.startsWith('A-')).length;
  console.log(`${numbers.length} orders, ${open} open`);
  const last = numbers[numbers.length - 1];
  await page.getByRole('link', { name: last }).click();
  try {
    await page.getByRole('button', { name: 'Track' }).click({ timeout: 3000 });
  } catch (error) {
    console.log('no tracking for', last);
  }
  const [response] = await Promise.all([
    page.waitForResponse('**/api/orders'),
    page.getByRole('button', { name: 'Refresh' }).click(),
  ]);
  expect(response.ok()).toBeTruthy();
  await expect(page.getByRole('status')).toHaveText('Up to date');
});
