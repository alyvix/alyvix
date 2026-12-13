// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

import { webkit, expect } from 'playwright/test';

const browser = await webkit.launch();
const context = await browser.newContext({ locale: 'fr-FR', timezoneId: 'Europe/Paris' });
const page = await context.newPage();
page.setDefaultTimeout(10000);
await page.goto('https://shop.example.com/fr/');
await page.getByRole('button', { name: 'Accepter' }).click();
await page.getByPlaceholder('Rechercher').fill('lampe');
await page.getByPlaceholder('Rechercher').press('Enter');
await expect(page.getByRole('listitem')).toHaveCount(3);
await expect(page).toHaveURL(/recherche/);
await page.getByRole('link', { name: 'Lampe de bureau' }).click();
await expect(page.locator('.price')).toHaveText('24,90 €');
await context.close();
await browser.close();
