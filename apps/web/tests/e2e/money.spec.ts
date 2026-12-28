/* Reveal, export, credits, payments and bounces, with the real core service and its worker. */
import { readFile } from 'node:fs/promises';
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { clearSearch } from '../support/real-core';
import { checkPage, seriousIssues } from './support/page-checks';
import { importPeople } from './support/people';
import {
  ids,
  origin,
  rowsOf,
  signIn,
  startAdmin,
  staffTest as test,
} from './support/staff';

test.use({ actionTimeout: 10_000 });
startAdmin({ search: true });
// After a failure, the next test gets new people. They also must be in the team.
test.beforeAll(async () => {
  const { id: teamId } = await prisma.team.upsert({
    where: { slug: SLUG },
    create: { name: NAME, slug: SLUG },
    update: {},
  });
  await prisma.teamMember.createMany({
    data: [
      { teamId, userId: ids.operations, role: 'OWNER' },
      { teamId, userId: ids.support, role: 'MEMBER' },
    ],
  });
});
test.afterAll(async () => {
  await clearSearch();
});

const NAME = 'Money team';
const SLUG = 'money-team';
const at = (name: string) => `/teams/${SLUG}/${name}`;
const HEADER = [
  ...['first_name', 'last_name', 'title', 'company_name', 'website'],
  ...[
    'primary_email',
    'primary_email_status',
    'primary_email_last_checked_date',
    'country', // The market gates hide a person without a country.
  ],
];
const today = new Date().toISOString().slice(0, 10);
// The status is new, so an export needs no email server. One address does not work.
const people = Array.from({ length: 6 }, (_, i) => {
  const name = `Buyer${String.fromCharCode(97 + i)}`;
  const status = i === 5 ? 'Undeliverable' : 'Deliverable';
  return [
    ...[name, 'Tester', 'CTO', 'Acme', 'acme.example'],
    ...[`${name.toLowerCase()}@acme.example`, status, today, 'India'],
  ].join(',');
});
const rows = (page: Page) => rowsOf(page, 'People');
const credits = (page: Page, number: number) =>
  expect(
    page.getByRole('main').getByText(`${number} credits available`)
  ).toBeVisible();
const saveCountry = async (page: Page, name: string) => {
  await page
    .getByRole('combobox', { name: 'Billing country' })
    .selectOption(name);
  await page.getByRole('button', { name: 'Save the country' }).click();
  await expect(page.getByText('The billing country is saved.')).toBeVisible();
};
const select = (page: Page, name: string) =>
  page.getByLabel(`Select ${name} Tester`).check();

test('a member shows the contacts of a record for one credit', async ({
  page,
}) => {
  test.setTimeout(150_000);
  const team = await prisma.team.findUniqueOrThrow({ where: { slug: SLUG } });
  await signIn(page, 'operations');
  await importPeople(page, HEADER, people);
  await expect
    .poll(
      async () => {
        const answer = await page.request.post(
          '/api/core/v1/search/person/total',
          { headers: { origin, 'x-account-id': team.id }, data: {} }
        );
        return (await answer.json()).total;
      },
      { timeout: 30_000 }
    )
    .toBe(6);

  await page.goto(at('search'));
  await expect(rows(page)).toHaveCount(6);
  await credits(page, 25);
  const open = page.getByRole('button', { name: /^Show contacts/ });
  await expect(open).toBeDisabled();
  await expect(page.getByRole('main')).not.toContainText(/buyera@/i);

  // The keyboard is sufficient.
  await page.getByLabel('Select Buyera Tester').press('Space');
  await open.press('Enter');
  const dialog = page.getByRole('dialog', {
    name: 'Show contacts of 1 record',
  });
  await expect(dialog.getByRole('status')).toHaveText('1 credit');
  expect(await seriousIssues(page)).toEqual([]);
  const show = dialog.getByRole('button', { name: 'Show contacts' });
  await show.press('Enter');
  await expect(dialog).toContainText('select the billing country');
  // The open dialog hides the page from the roles.
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await credits(page, 25);
  await page.goto(at('billing'));
  await expect(
    page.getByRole('button', { name: /^Buy/ }).first()
  ).toBeDisabled();
  await saveCountry(page, 'United States');
  await page.goto(at('search'));
  await page.getByLabel('Select Buyera Tester').press('Space');
  await open.click();
  // The button is off until the price is known, and a key press does not wait for it.
  await expect(show).toBeEnabled();
  await show.press('Enter');
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('main')).toContainText('buyera@acme.example');
  await credits(page, 24);

  // The same record is free now.
  await open.click();
  await expect(dialog.getByRole('status')).toHaveText('No credits');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await checkPage(page, 'search-reveal');
});

test('an export shows its price, its progress, the file and the receipt', async ({
  page,
}) => {
  test.setTimeout(90_000);
  await signIn(page, 'operations');
  await page.goto(at('search'));
  for (const name of ['Buyera', 'Buyerb', 'Buyerc', 'Buyerf'])
    await select(page, name);
  await page.getByRole('button', { name: 'Export (4)' }).click();
  const dialog = page.getByRole('dialog', {
    name: 'Export 4 selected records',
  });
  await expect(dialog.getByRole('status')).toContainText('credits maximum');
  // The free plan has no phone numbers.
  await expect(dialog.getByText(/^Not in the file/)).toContainText('phone');
  expect(await seriousIssues(page)).toEqual([]);
  await dialog.getByRole('button', { name: 'Start the export' }).click();
  await expect(page).toHaveURL(at('exports'));

  const row = rowsOf(page, 'Exports').first();
  await expect(row).toContainText('Complete', { timeout: 40_000 });
  // The first record has a paid email, and the last email does not work.
  await expect(row).toContainText('3 of 4');
  await expect(row).toContainText('The email does not work: 1');
  await credits(page, 22);
  const download = page.waitForEvent('download');
  await row.getByRole('button', { name: /^Download/ }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.csv$/);
  const text = await readFile(await file.path(), 'utf8');
  expect(text).toContain('buyerb@acme.example');
  expect(text).not.toContain('buyerf@acme.example');

  await row.getByRole('button', { name: /^Receipt/ }).click();
  const receipt = page.getByRole('dialog', { name: 'Receipt' });
  await expect(receipt).toContainText('SHA-256');
  await expect(receipt).toContainText('The email does not work: 1');
  expect(await seriousIssues(page)).toEqual([]);
  await receipt.getByRole('button', { name: 'Close' }).click();
  await checkPage(page, 'exports');
});

test('an owner buys credits, and closes a different payment', async ({
  page,
}) => {
  const sent: Record<string, unknown>[] = [];
  let answer: Record<string, unknown> = {};
  await page.route('**/api/core/v1/payments/checkout', (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: answer });
  });
  // The real script comes from Razorpay. This one shows that the policy permits it.
  await page.route('https://checkout.razorpay.com/v1/checkout.js', (route) =>
    route.fulfill({
      contentType: 'text/javascript',
      body: `window.Razorpay = function (options) {
        this.open = () => { sessionStorage.setItem('opened', JSON.stringify(options)); options.modal.ondismiss(); };
      };`,
    })
  );
  await signIn(page, 'operations');
  await page.goto(at('billing'));
  const buy = page.getByRole('button', { name: /^Buy/ }).last();
  await expect(buy).toBeVisible();
  await checkPage(page, 'billing');

  answer = {
    order: 'one',
    provider: 'stripe',
    url: `${origin}${at('billing')}?checkout=done`,
    key_id: null,
    order_ref: null,
    subscription_ref: null,
  };
  await buy.click();
  await expect(page.getByText(/The credits come when/)).toBeVisible();
  await page.getByRole('button', { name: 'Close message' }).click();
  await expect(page).toHaveURL(at('billing'));

  await saveCountry(page, 'India');
  await expect(page.getByText(/₹/).first()).toBeVisible();
  answer = {
    order: 'two',
    provider: 'razorpay',
    url: null,
    key_id: 'rzp_test',
    order_ref: 'order_2',
    subscription_ref: null,
  };
  await buy.click();
  await expect(page.getByText('You closed the payment.')).toBeVisible();
  const opened = await page.evaluate(() => sessionStorage.getItem('opened'));
  expect(JSON.parse(opened!)).toMatchObject({
    key: 'rzp_test',
    order_id: 'order_2',
  });
  expect(sent.map(({ country }) => country)).toEqual(['US', 'IN']);
  expect(sent[0].key).not.toBe(sent[1].key);
});

test('an owner limits a member, and a member cannot pay', async ({ page }) => {
  await signIn(page, 'operations');
  await page.goto(at('billing'));
  const limits = rowsOf(page, 'Limits of the members');
  const sven = limits.filter({ hasText: 'Sven Support' });
  await sven.getByRole('button', { name: /^Change/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Limit of Sven Support' });
  await dialog.getByLabel('Credits each month').fill('1.5');
  await dialog.getByRole('button', { name: 'Save the limit' }).click();
  await expect(dialog.getByText('Write a whole number')).toBeVisible();
  await dialog.getByLabel('Credits each month').fill('7');
  await dialog.getByRole('button', { name: 'Save the limit' }).click();
  await expect(sven).toContainText('7');

  await signIn(page, 'support');
  await page.goto(at('billing'));
  await expect(page.getByText('0 of 7')).toBeVisible();
  await expect(page.getByText('The owner of the team buys')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Buy/ })).toHaveCount(0);
  await checkPage(page, 'billing-member');

  // The billing role pays, and it cannot read the list of the members.
  await prisma.teamMember.updateMany({
    where: { userId: ids.support },
    data: { role: 'BILLING' },
  });
  await page.goto(at('billing'));
  await expect(
    page.getByRole('button', { name: /^Buy/ }).first()
  ).toBeVisible();
  await expect(page.getByText('Limits of the members')).toHaveCount(0);
});

test('a report of a bounce gives the result of each line', async ({ page }) => {
  await signIn(page, 'operations');
  await page.goto(at('billing'));
  const file = page.getByLabel('File', { exact: true });
  await page.getByRole('button', { name: 'Send the report' }).click();
  await expect(page.getByText(/^Select a CSV/)).toBeVisible();
  await file.setInputFiles({
    name: 'bounces.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      `email,code\nbuyerb@acme.example,5.1.1\nstranger@acme.example,5.1.1\n`
    ),
  });
  await page.getByRole('button', { name: 'Send the report' }).click();
  // A new account waits for the staff.
  await expect(page.getByText('Our staff look at these: 1')).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText('Not accepted: 1')).toBeVisible();
  expect(await seriousIssues(page)).toEqual([]);
});

test('staff approve a customer, add credits and change a plan', async ({
  page,
}) => {
  await signIn(page, 'superadmin');
  await page.goto('/admin/customers');
  await page.getByLabel('Name, address or ID of a team').fill('money');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  const row = rowsOf(page, 'Customers');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('Not approved');
  await checkPage(page, 'admin-customers');

  await row.getByRole('button', { name: /^Settings/ }).click();
  const settings = page.getByRole('dialog', { name: `Settings of ${NAME}` });
  await settings.getByLabel('Status').selectOption('approved');
  await settings.getByRole('button', { name: 'Save the customer' }).click();
  await expect(settings.getByText(/Give a reason/)).toBeVisible();
  expect(await seriousIssues(page)).toEqual([]);
  await settings.getByLabel('Reason').fill('A good customer');
  await settings.getByRole('button', { name: 'Save the customer' }).click();
  await expect(settings).toHaveCount(0);
  await expect(row).toContainText('Approved');

  await row.getByRole('button', { name: /^Credits/ }).click();
  const form = page.getByRole('dialog', { name: `Credits of ${NAME}` });
  await form.getByLabel('Credits', { exact: false }).first().fill('500');
  await form.getByLabel('Reason').fill('A test of the product');
  await form.getByRole('button', { name: 'Change the credits' }).click();
  await expect(form).toHaveCount(0);
  const change = rowsOf(page, 'Credit changes').first();
  await expect(change).toContainText('+500');
  await expect(change).toContainText('Done');

  await page.goto('/admin/plans');
  const price = page.getByLabel('Month, USD').nth(1);
  const old = await price.inputValue();
  await price.fill(`${Number(old) + 1}`);
  await page.getByRole('button', { name: 'Review the change' }).click();
  const review = page.getByRole('alertdialog', { name: 'Change the plans' });
  await expect(review).toContainText(`${Number(old) + 1}`);
  expect(await seriousIssues(page)).toEqual([]);
  await review.getByLabel('Reason').fill('A new price');
  await review.getByRole('button', { name: 'Save the plans' }).click();
  await expect(review).toHaveCount(0);
  await expect(rowsOf(page, 'History')).toHaveCount(2);
  await checkPage(page, 'admin-plans');

  // The report of the new account waits for this decision.
  await page.goto('/admin/customers');
  const report = rowsOf(page, 'Bounce reports');
  await expect(report).toHaveCount(1);
  await expect(report).toContainText('less than 7 days old');
  await report.getByRole('button', { name: /^Approve/ }).click();
  const decision = page.getByRole('alertdialog', {
    name: 'Approve the bounce report',
  });
  expect(await seriousIssues(page)).toEqual([]);
  await decision.getByLabel('Reason').fill('The address does not exist');
  await decision.getByRole('button', { name: 'Approve' }).click();
  await expect(decision).toHaveCount(0);
  await expect(page.getByText('No report waits')).toBeVisible();

  // The customer sees the credits.
  await signIn(page, 'operations');
  await page.goto(at('search'));
  // 22 credits, 500 from staff, and 1 for the bounce.
  await expect(async () => {
    await page.reload();
    await credits(page, 523);
  }).toPass({ timeout: 30_000 });
});
