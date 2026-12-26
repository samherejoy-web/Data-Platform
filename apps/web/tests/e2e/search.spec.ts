/* The search page with the real core service, its worker and a real OpenSearch. */
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { clearSearch } from '../support/real-core';
import { checkPage, seriousIssues } from './support/page-checks';
import {
  core,
  ids,
  origin,
  rowsOf,
  signIn,
  staffTest as test,
  startAdmin,
} from './support/staff';

// A wrong name in a test fails quickly.
test.use({ actionTimeout: 10_000 });
startAdmin({ search: true });
test.afterAll(async () => {
  await clearSearch();
});

const SLUG = 'search-team';
const PAGE = `/teams/${SLUG}/search`;
const cities = ['Pune', 'Mumbai', 'Austin'];
const HEADER = [
  ...['first_name', 'last_name', 'title', 'company_name', 'website', 'city'],
  ...['employee_count', 'primary_email', 'person_linkedin_url'],
];
// 30 persons: 10 in each city. The first person of each group of three has a link.
const people = Array.from({ length: 30 }, (_, i) => {
  const name = `Name${String.fromCharCode(97 + (i % 26))}${i < 26 ? '' : 'z'}`;
  return [
    ...[name, 'Tester', i % 2 ? 'CTO' : 'Sales Manager'],
    ...[`Company ${i % 5}`, `company${i % 5}.example`, cities[i % 3]],
    ...[`${(i % 5) * 100 + 50}`, `${name}.tester@company${i % 5}.example`],
    i % 3 ? '' : `https://www.linkedin.com/in/${name.toLowerCase()}`,
  ].join(',');
});

/** Loads the persons through the API. The import page has its own tests. */
const importPeople = async (page: Page) => {
  const imports = `${core}/imports`;
  const headers = { origin };
  const text = [HEADER.join(','), ...people].join('\n');
  const made = await page.request.post(imports, {
    headers,
    data: {
      filename: 'people.csv',
      size_bytes: text.length,
      source_name: 'Search test',
    },
  });
  expect(made.status(), await made.text()).toBe(201);
  const batch = `${imports}/${(await made.json()).id}`;
  const read = async () => (await page.request.get(batch)).json();
  const until = async (status: string) => {
    await expect
      .poll(async () => (await read()).status, { timeout: 30_000 })
      .toBe(status);
    return read();
  };
  const part = await page.request.put(`${batch}/parts/1`, {
    headers: { ...headers, 'content-type': 'application/octet-stream' },
    data: Buffer.from(text),
  });
  expect(part.status()).toBe(204);
  await page.request.post(`${batch}/complete`, { headers });
  let now = await until('mapping');
  const mapping = HEADER.map((key, position) => ({
    position,
    action: 'map',
    key,
  }));
  const saved = await page.request.put(`${batch}/mapping`, {
    headers,
    data: { version: now.version, mapping },
  });
  expect((await saved.json()).problems, await saved.text()).toEqual({});
  for (const [step, status] of [
    ['dry-run', 'ready'],
    ['start', 'done'],
  ]) {
    now = await read();
    const sent = await page.request.post(`${batch}/${step}`, {
      headers,
      data: { version: now.version },
    });
    expect(sent.ok(), await sent.text()).toBe(true);
    now = await until(status);
  }
  expect(now.counts.created).toBe(30);
};

const total = (page: Page, text: string) =>
  expect(
    page.getByRole('status').filter({ hasText: new RegExp(`^${text}$`) })
  ).toBeVisible();
const rows = (page: Page) => rowsOf(page, 'People');
const filters = (page: Page) => page.getByRole('list', { name: 'Filters' });
const addFilter = async (page: Page, field: string) => {
  await page.getByRole('button', { name: 'Add filter' }).click();
  const dialog = page.getByRole('dialog', { name: 'Add filter' });
  await dialog
    .getByLabel('Field', { exact: true })
    .selectOption({ label: field });
  return dialog;
};

test('the search finds the imported persons', async ({ page }) => {
  test.setTimeout(150_000);
  const team = await prisma.team.create({
    data: { name: 'Search team', slug: SLUG },
  });
  for (const role of ['operations', 'support'] as const)
    await prisma.teamMember.create({
      data: { teamId: team.id, userId: ids[role], role: 'MEMBER' },
    });
  await signIn(page, 'operations');
  await importPeople(page);
  // The worker copies the records to the index.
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
    .toBe(30);

  await page.goto(PAGE);
  await total(page, '30 people');
  await expect(rows(page)).toHaveCount(25);
  // The contact values are hidden.
  await expect(rows(page).first()).toContainText(/n•••@company\d\.example/i);
  await expect(page.getByRole('main')).not.toContainText('.tester@');
  await checkPage(page, 'search');

  // Page numbers, and a different page size.
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(rows(page)).toHaveCount(5);
  await expect(page.getByText('26 to 30')).toBeVisible();
  await page.getByLabel('Rows', { exact: true }).selectOption('50');
  await expect(rows(page)).toHaveCount(30);
});

test('a person edits the filters of a sentence before the search', async ({
  page,
}) => {
  await signIn(page, 'support');
  await page.goto(PAGE);
  await total(page, '30 people');
  await page.getByLabel('Describe who you want').fill('CTOs in Pune xyzzy');
  await page.keyboard.press('Enter');
  await expect(filters(page)).toContainText('Pune');
  await expect(page.getByText(/Not used:.*xyzzy/)).toBeVisible();
  // The search did not use the filters yet.
  await total(page, '30 people');
  await page.getByRole('button', { name: 'Show results' }).click();
  await total(page, '5 people');

  // Change the city filter. The counts ignore the filter that is open.
  await filters(page)
    .getByRole('button', { name: /^(?!Remove).*Pune/ })
    .click();
  const dialog = page.getByRole('dialog', { name: 'Change filter' });
  const mumbai = dialog.getByRole('button', { name: /^Mumbai/ });
  await expect(mumbai).toContainText('5');
  expect(await seriousIssues(page)).toEqual([]);
  await mumbai.click();
  await expect(mumbai).toHaveAttribute('aria-pressed', 'true');
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await total(page, '10 people');

  await page.getByRole('button', { name: 'Clear all' }).click();
  await total(page, '30 people');
});

test('filters, sort and columns make a view that a colleague can open', async ({
  page,
}) => {
  await signIn(page, 'support');
  await page.goto(PAGE);

  // A filter needs a value. The keyboard is sufficient.
  const dialog = await addFilter(page, 'City');
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await expect(dialog.getByRole('alert')).toContainText('one value');
  await dialog.getByLabel('Values', { exact: true }).fill('Pune\nAustin');
  await dialog.getByLabel('Exclude these records').check();
  await dialog.getByRole('button', { name: 'Apply' }).press('Enter');
  await total(page, '10 people');
  await expect(filters(page)).toContainText('City not: is Pune or Austin');

  // Sort down with two clicks.
  const header = page.getByRole('columnheader', { name: 'Full name' });
  await header.getByRole('button').click();
  await expect(header).toHaveAttribute('aria-sort', 'ascending');
  await header.getByRole('button').click();
  await expect(header).toHaveAttribute('aria-sort', 'descending');
  await expect(rows(page).first()).toContainText('Namez');

  // Hide, pin and add a column.
  await page.getByRole('button', { name: 'Columns' }).click();
  const columns = page.getByRole('dialog', { name: 'Columns' });
  await columns.getByRole('button', { name: 'Hide City' }).click();
  await columns.getByLabel('Pin Title').check();
  await columns
    .getByLabel('Add a column')
    .selectOption({ label: 'First name' });
  expect(await seriousIssues(page)).toEqual([]);
  await columns.getByRole('button', { name: 'Done' }).click();
  await expect(page.getByRole('columnheader', { name: 'City' })).toHaveCount(0);
  await expect(page.getByRole('columnheader').nth(1)).toHaveText('Title');
  await expect(page.getByRole('columnheader').last()).toHaveText('First name');

  // Save it.
  await page.getByRole('button', { name: 'Saved views' }).click();
  await page.getByRole('menuitem', { name: 'Save as a new view' }).click();
  const naming = page.getByRole('dialog', { name: 'Save as a new view' });
  await naming.getByLabel('Name').fill('Mumbai people');
  await naming.getByRole('button', { name: 'Save view' }).click();
  await expect(page).toHaveURL(/view=/);
  const address = page.url();
  await expect(naming).toHaveCount(0);

  // A colleague opens the address.
  await signIn(page, 'operations');
  await page.goto(address);
  await expect(filters(page)).toContainText('City not: is Pune or Austin');
  await total(page, '10 people');
  await expect(page.getByRole('columnheader').nth(1)).toHaveText('Title');
  await expect(rows(page).first()).toContainText('Namez');
  await checkPage(page, 'search-view');

  // The colleague deletes it.
  await page.getByRole('button', { name: 'Mumbai people' }).click();
  await page.getByRole('menuitem', { name: 'Delete this view' }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Delete' })
    .click();
  await expect(page.getByRole('button', { name: 'Saved views' })).toBeVisible();
  await page.goto(address);
  await expect(page.getByText('This view does not exist now.')).toBeVisible();
});

test('the links open the stored addresses in a new tab', async ({ page }) => {
  await signIn(page, 'support');
  await page.goto(PAGE);
  await total(page, '30 people');
  const person = page.getByRole('link', { name: 'Namea Tester on LinkedIn' });
  await expect(person).toHaveAttribute(
    'href',
    /^https:\/\/www\.linkedin\.com\/in\/namea\/?$/
  );
  await expect(person).toHaveAttribute('target', '_blank');
  await expect(person).toHaveAttribute('rel', /noopener/);
  await expect(
    page.getByRole('link', { name: 'Website of Company 0' }).first()
  ).toHaveAttribute('href', 'https://company0.example/');
});

test('companies have their own search', async ({ page }) => {
  await signIn(page, 'support');
  await page.goto(PAGE);
  await page.getByRole('button', { name: 'Companies' }).click();
  await total(page, '5 companies');
  await expect(rowsOf(page, 'Companies').first()).toContainText('Company 4');
  const dialog = await addFilter(page, 'Employees');
  await dialog.getByLabel('Condition').selectOption({ label: 'is between' });
  await dialog.getByLabel('From').fill('200');
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await expect(filters(page)).toContainText('200 or more');
  await total(page, '3 companies');
});

test('an error has a button for the next try', async ({ page }) => {
  await signIn(page, 'support');
  let faults = 1;
  await page.route('**/api/core/v1/search/person', (route) =>
    faults-- > 0
      ? route.fulfill({
          status: 503,
          json: {
            error: {
              code: 'search_unavailable',
              message: 'The search does not answer. Try again.',
            },
          },
        })
      : route.fallback()
  );
  await page.goto(PAGE);
  const alert = page.getByRole('main').getByRole('alert');
  await expect(alert).toContainText('The search did not work');
  await alert.getByRole('button', { name: 'Try again' }).click();
  await total(page, '30 people');
});
