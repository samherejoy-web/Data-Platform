/* A person without an account removes their data with a link in an email. */
import { expect } from '@playwright/test';
import { linkFromMail } from '../support/mail';
import { startAdmin, staffTest as test } from '../support/staff';

startAdmin();

test('a person removes their data with only the keyboard', async ({ page }) => {
  const email = `opt-out-${Date.now()}@person.example`;
  await page.goto('/opt-out');
  await page.getByLabel('Email').focus();
  await page.keyboard.type(email);
  await page.keyboard.press('Enter');
  await expect(page.getByRole('status')).toContainText('We sent an email');

  const link = await linkFromMail(email, /^Remove your data/, '/opt-out');
  await page.goto(link);
  const button = page.getByRole('button', { name: 'Remove my data' });
  await button.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('status')).toContainText('is on our list');

  // The link works one time.
  await page.goto(link);
  await button.click();
  await expect(page.getByText('This link ended')).toBeVisible();
  await page.getByRole('link', { name: 'Ask for a new link' }).click();
  await expect(page).toHaveURL('/opt-out');
  await expect(page.getByLabel('Email')).toBeVisible();
});

test('the sign-in page has a link for a person without an account', async ({
  page,
}) => {
  await page.goto('/auth/login');
  await page.getByRole('link', { name: 'Remove my data' }).click();
  await expect(page).toHaveURL('/opt-out');
});
