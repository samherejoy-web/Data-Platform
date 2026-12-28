/* The control pages of the staff, with the real core service. */
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { checkPage, seriousIssues, tabTo } from '../support/page-checks';
import {
  core,
  origin,
  rowsOf,
  signIn,
  startAdmin,
  staffTest as test,
} from '../support/staff';

test.use({ actionTimeout: 10_000 });
startAdmin();

const card = (page: Page, name: string) => page.getByRole('region', { name });

test('two persons remove an entry of the suppression list', async ({
  page,
}) => {
  test.setTimeout(90_000);
  const email = `gone-${Date.now()}@person.example`;
  await signIn(page, 'compliance');
  await page.goto('/admin/suppression');
  const add = card(page, 'Add a person');
  // Only with the keyboard.
  await tabTo(page, add.getByLabel('Value'));
  await page.keyboard.type(email);
  await add.getByLabel('Reason').focus();
  await page.keyboard.type(`Ask ${email}`);
  await add.getByRole('button', { name: 'Add to the list' }).focus();
  await page.keyboard.press('Enter');
  // The audit log keeps the reason, so it must not name the person.
  await expect(add.getByLabel('Reason')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  await add.getByLabel('Reason').fill('The person asked us');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  const entries = rowsOf(page, 'Entries');
  await expect(entries).toHaveCount(1);
  await expect(entries).toContainText('The person asked us');
  expect(await page.content()).not.toContain(email);

  const find = page.getByRole('search', { name: 'Find a person' });
  await find.getByLabel('Value').fill(email.toUpperCase());
  await find.getByRole('button', { name: 'Find' }).click();
  await expect(rowsOf(page, 'Entries of this person')).toHaveCount(1);

  const file = card(page, 'Add a file');
  await file
    .getByLabel('File', { exact: false })
    .first()
    .setInputFiles({
      name: 'list.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(`${email}\none@b.example;x\nnot a value\n`),
    });
  await file.getByLabel('Reason').fill('The list of a customer');
  await file.getByRole('button', { name: 'Add the file' }).click();
  await expect(file.getByRole('status')).toContainText(
    'Lines that are not correct: 3.'
  );
  await checkPage(page, 'admin-suppression');

  await entries
    .last()
    .getByRole('button', { name: /^Remove/ })
    .click();
  const ask = page.getByRole('alertdialog');
  await ask.getByLabel('Reason').fill('The person wants to come back');
  expect(await seriousIssues(page)).toEqual([]);
  await ask.getByRole('button', { name: 'Ask for the removal' }).click();
  const requests = rowsOf(page, 'Requests to remove an entry');
  await expect(requests).toContainText('A second person must approve it.');
  await expect(requests.getByRole('button', { name: /^Approve/ })).toHaveCount(
    0
  );

  await signIn(page, 'superadmin');
  await page.goto('/admin/suppression');
  await requests.getByRole('button', { name: /^Approve/ }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Remove the entry' })
    .click();
  await expect(entries.last()).toContainText('Removed');

  // Support adds a person, and cannot remove one.
  await signIn(page, 'support');
  await page.goto('/admin/suppression');
  await expect(entries.first()).toBeVisible();
  await expect(entries.getByRole('button')).toHaveCount(0);
});

test('compliance opens and closes a market', async ({ page }) => {
  await signIn(page, 'compliance');
  await page.goto('/admin/gates');
  const open = rowsOf(page, 'Open markets');
  await expect(open).toHaveCount(2);
  await page.getByLabel('Country code to open').fill('zz');
  await page.getByRole('button', { name: 'Add the market' }).click();
  await expect(page.getByText(/Write the code of a country/)).toBeVisible();
  await page.getByLabel('Country code to open').fill('sg');
  await page.getByLabel('growth').check();
  await page.getByRole('button', { name: 'Add the market' }).click();
  await expect(open).toHaveCount(3);
  await open.filter({ hasText: 'United States' }).getByRole('button').click();
  await page.getByRole('button', { name: /Accept buyers in Germany/ }).click();
  await expect(page.getByText('3 changes are not saved.')).toBeVisible();
  await checkPage(page, 'admin-gates');

  await page.getByRole('button', { name: 'Review the change' }).click();
  const review = page.getByRole('alertdialog', { name: 'Change the markets' });
  await expect(review).toContainText('Closes United States');
  await expect(review).toContainText('Opens Singapore');
  expect(await seriousIssues(page)).toEqual([]);
  await review.getByLabel('Reason').fill('A new contract');
  await review.getByRole('button', { name: 'Save the markets' }).click();
  await expect(review).toHaveCount(0);
  await expect(rowsOf(page, 'History')).toHaveCount(2);
  await expect(open).toHaveCount(2);
  await expect(page.getByText(/changes are not saved/)).toHaveCount(0);

  await signIn(page, 'support');
  await page.goto('/admin/gates');
  await expect(page.getByText(/^Open: India, Singapore/)).toBeVisible();
  await expect(open).toHaveCount(0);
});

test('operations see the jobs, and start no index without a search', async ({
  page,
}) => {
  await signIn(page, 'operations');
  await page.goto('/admin/jobs');
  await expect(page.getByText('No jobs with this state')).toBeVisible();
  await page
    .getByRole('button', { name: 'Make the index of people again' })
    .click();
  const ask = page.getByRole('alertdialog');
  await ask.getByLabel('Reason').fill('A test of the page');
  await ask.getByRole('button', { name: 'Make the index' }).click();
  await expect(ask.getByRole('alert')).toContainText('has no search');
  await ask.getByRole('button', { name: 'Cancel' }).click();
  await page.getByLabel('State').selectOption('failed');
  await checkPage(page, 'admin-jobs');
});

test('support looks at the pages of a customer and changes nothing', async ({
  page,
}) => {
  test.setTimeout(90_000);
  const team = await prisma.team.create({
    data: { name: 'Viewed team', slug: `viewed-${Date.now()}` },
  });
  await signIn(page, 'support');
  await page.goto('/admin/customers');
  await page.getByLabel('Name, address or ID of a team').fill('Viewed');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  const row = rowsOf(page, 'Customers');
  await expect(row).toHaveCount(1);
  await expect(row.getByRole('button')).toHaveCount(0);
  await row.getByRole('link', { name: 'Viewed team' }).click();
  await expect(page.getByText('Credits used in 30 days')).toBeVisible();
  await expect(page.getByText('Last payments')).toHaveCount(0);
  await checkPage(page, 'admin-customer');

  // Without a start, the pages are closed.
  const headers = { 'x-account-id': team.id, origin };
  const ledger = '/api/core/v1/credits/ledger';
  expect((await page.request.get(ledger, { headers })).status()).toBe(403);
  await page.goto(`/admin/customers/${team.id}/view`);
  await expect(page.getByText(/is not open/)).toBeVisible();
  await page.getByRole('link', { name: 'Go to Viewed team' }).click();

  await page.getByRole('button', { name: 'View as this customer' }).click();
  const ask = page.getByRole('alertdialog');
  await ask.getByLabel('Reason').fill('A question about an export');
  await ask.getByRole('button', { name: 'Start the view' }).click();
  const banner = page.getByRole('region', { name: 'View as a customer' });
  await expect(banner).toContainText('You can only read.');
  await expect(page.getByRole('button', { name: 'Companies' })).toBeVisible();
  await expect(
    page.getByRole('button', { name: /^(Show contacts|Export)/ })
  ).toHaveCount(0);
  await page.getByRole('tab', { name: 'Credits and billing' }).click();
  await expect(
    page.getByRole('heading', { name: 'Credits and billing' })
  ).toBeVisible();
  await expect(page.getByRole('button', { name: /^Buy/ })).toHaveCount(0);
  await checkPage(page, 'admin-view');
  await page.getByRole('tab', { name: 'Exports' }).click();
  await expect(banner).toBeVisible();

  expect((await page.request.get(ledger, { headers })).status()).toBe(200);
  const spend = await page.request.post('/api/core/v1/views', {
    headers,
    data: { name: 'x', filters: {}, columns: [] },
  });
  expect((await spend.json()).error.code).toBe('view_only');

  await banner.getByRole('button', { name: 'End the view' }).click();
  await expect(page).toHaveURL(`/admin/customers/${team.id}`);
  expect((await page.request.get(ledger, { headers })).status()).toBe(403);

  // The audit log has the start and the reason.
  await signIn(page, 'compliance');
  const audit = await page.request.get(`${core}/audit?action=view.start`);
  expect((await audit.json()).rows[0]).toMatchObject({
    target: `account:${team.id}`,
    reason: 'A question about an export',
  });
});

test('each role sees its part of the overview', async ({ page }) => {
  await signIn(page, 'superadmin');
  await page.goto('/admin');
  await expect(card(page, 'Last 30 days')).toContainText('Active customers');
  await expect(card(page, 'System')).toContainText('No search yet');
  await checkPage(page, 'overview-numbers');
  await signIn(page, 'operations');
  await page.goto('/admin');
  await expect(card(page, 'System')).toBeVisible();
  await expect(card(page, 'Last 30 days')).toHaveCount(0);
});
