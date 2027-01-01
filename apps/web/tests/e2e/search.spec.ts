/* The search page with the real core service, its worker and a real OpenSearch. */
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { clearSearch } from '../support/real-core';
import { checkPage, seriousIssues, tabTo } from './support/page-checks';
import { importPeople } from './support/people';
import {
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
  ...['employee_count', 'primary_email', 'person_linkedin_url', 'country'],
];
// The market gates hide a person without a country.
// 30 persons: 10 in each city. The first person of each group of three has a link.
const people = Array.from({ length: 30 }, (_, i) => {
  const name = `Name${String.fromCharCode(97 + (i % 26))}${i < 26 ? '' : 'z'}`;
  return [
    ...[name, 'Tester', i % 2 ? 'CTO' : 'Sales Manager'],
    ...[`Company ${i % 5}`, `company${i % 5}.example`, cities[i % 3]],
    ...[`${(i % 5) * 100 + 50}`, `${name}.tester@company${i % 5}.example`],
    i % 3 ? '' : `https://www.linkedin.com/in/${name.toLowerCase()}`,
    i % 3 === 2 ? 'United States' : 'India',
  ].join(',');
});

const total = (page: Page, text: string) =>
  expect(
    page.getByRole('status').filter({ hasText: new RegExp(`^${text}$`) })
  ).toBeVisible();
const rows = (page: Page) => rowsOf(page, 'People');
const filters = (page: Page) =>
  page.getByRole('list', { name: 'Filters', exact: true });
const panelOf = (page: Page) =>
  page.getByRole('region', { name: 'Filter panel' });
/** Opens one filter in the panel, as a person does it. */
const addFilter = async (page: Page, field: string) => {
  const panel = panelOf(page);
  await page.getByRole('button', { name: 'Add filter' }).click();
  await panel.getByLabel('Find a filter').fill(field);
  const toggle = panel.getByRole('button', {
    name: new RegExp(`^${field}( \\d+ active.*)?$`),
  });
  if ((await toggle.getAttribute('aria-expanded')) === 'false')
    await toggle.click();
  return panel.getByRole('group', { name: field, exact: true });
};

/** The bodies of the searches from now on. */
const watchSearches = (page: Page) => {
  const bodies: { cursor: string | null; page: number }[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/search\/person$/.test(request.url()))
      bodies.push(request.postDataJSON());
  });
  return bodies;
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
  await importPeople(page, HEADER, people);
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
  const bodies = watchSearches(page);
  await page.getByLabel('Describe who you want').fill('CTOs in Pune xyzzy');
  await page.keyboard.press('Enter');
  await expect(filters(page)).toContainText('Pune');
  await expect(page.getByText(/Not used:.*xyzzy/)).toBeVisible();
  // The search did not use the filters yet.
  expect(bodies).toEqual([]);
  await page.getByRole('button', { name: 'Show results' }).click();
  await total(page, '5 people');

  // Change the city filter. The counts ignore the filter that is open.
  await filters(page)
    .getByRole('button', { name: /^(?!Remove).*Pune/ })
    .click();
  // The filter is open in the page, without a dialog.
  const city = panelOf(page).getByRole('group', { name: 'City', exact: true });
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const mumbai = city.getByRole('button', { name: /^Mumbai/ });
  await expect(mumbai).toContainText('5');
  expect(await seriousIssues(page)).toEqual([]);
  await mumbai.click();
  await expect(mumbai).toHaveAttribute('aria-pressed', 'true');
  await total(page, '10 people');

  await page.getByRole('button', { name: 'Clear all' }).click();
  await total(page, '30 people');
});

test('filters, sort and columns make a view that a colleague can open', async ({
  page,
}) => {
  await signIn(page, 'support');
  await page.goto(PAGE);

  // A filter needs a value.
  const dialog = await addFilter(page, 'City');
  await dialog.getByLabel('Condition').selectOption('contains');
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await expect(dialog.getByRole('alert')).toContainText('one value');
  await dialog.getByLabel('Condition').selectOption('is');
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
  await expect(page.getByRole('columnheader').nth(2)).toHaveText('Title');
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
  await expect(page.getByRole('columnheader').nth(2)).toHaveText('Title');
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
  await page
    .context()
    .route('https://www.linkedin.com/**', (route) =>
      route.fulfill({ contentType: 'text/html', body: 'A profile' })
    );
  const opened = page.context().waitForEvent('page');
  await person.click();
  const tab = await opened;
  await expect(tab.getByText('A profile')).toBeVisible();
  expect(await tab.evaluate(() => window.opener)).toBeNull();
  await tab.close();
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

// The order of the answers. A slow answer must not change a newer search.

/** Holds the next request of this address until the test calls `release`. */
const hold = async (page: Page, address: string) => {
  let arrive = () => {};
  let release = () => {};
  const started = new Promise<void>((resolve) => (arrive = resolve));
  const gate = new Promise<void>((resolve) => (release = resolve));
  await page.route(
    address,
    async (route) => {
      arrive();
      await gate;
      await route.fallback();
    },
    { times: 1 }
  );
  return {
    started,
    /** Ends when the page has the answer and had time to show it. */
    release: async () => {
      const answer = page.waitForResponse(address);
      release();
      await (await answer).finished();
      await page.waitForTimeout(300);
    },
  };
};
const ROWS = '**/api/core/v1/search/person';
const SENTENCE = '**/api/core/v1/search/person/sentence';
const writeSentence = async (page: Page, text: string) => {
  await page.getByLabel('Describe who you want').fill(text);
  await page.keyboard.press('Enter');
};
const openPage = async (page: Page) => {
  await signIn(page, 'support');
  await page.goto(PAGE);
  await total(page, '30 people');
};

test('a late answer for a sentence does not change a different search', async ({
  page,
}) => {
  await openPage(page);
  const slow = await hold(page, SENTENCE);
  await writeSentence(page, 'CTOs in Pune');
  await slow.started;
  await page.getByRole('button', { name: 'Companies' }).click();
  await total(page, '5 companies');
  await slow.release();
  await expect(page.getByRole('button', { name: 'Show results' })).toHaveCount(
    0
  );
  await expect(filters(page)).not.toContainText('Pune');
});

test('a late answer for a sentence does not change an open filter', async ({
  page,
}) => {
  await openPage(page);
  const add = await addFilter(page, 'City');
  await add.getByLabel('Values', { exact: true }).fill('Pune');
  await add.getByRole('button', { name: 'Apply' }).click();
  await total(page, '10 people');

  const slow = await hold(page, SENTENCE);
  await writeSentence(page, 'CTOs in Mumbai');
  await slow.started;
  await filters(page)
    .getByRole('button', { name: /^City is Pune/ })
    .click();
  const city = panelOf(page).getByRole('group', { name: 'City', exact: true });
  await city.getByRole('button', { name: /^Austin/ }).click();
  await city.getByRole('button', { name: /^Pune/ }).click();
  await slow.release();
  await expect(filters(page)).toContainText('City is Austin');
  await expect(filters(page)).not.toContainText('Mumbai');
  await expect(
    page.getByText('You changed the search before the answer came')
  ).toBeVisible();
  await total(page, '10 people');
});

test('a new view has the filters that the page shows', async ({ page }) => {
  await openPage(page);
  await writeSentence(page, 'people in Pune');
  await expect(filters(page)).toContainText('Pune');
  await page.getByRole('button', { name: 'Saved views' }).click();
  await page.getByRole('menuitem', { name: 'Save as a new view' }).click();
  const naming = page.getByRole('dialog', { name: 'Save as a new view' });
  await naming.getByLabel('Name').fill('Pune people');
  await naming.getByRole('button', { name: 'Save view' }).click();
  await expect(naming).toHaveCount(0);
  await expect(page).toHaveURL(/view=/);
  await page.reload();
  await expect(filters(page)).toContainText('Pune');
  await total(page, '10 people');
});

test('all pages of a search use one place in time', async ({ page }) => {
  await openPage(page);
  const bodies = watchSearches(page);

  // A new column keeps the rows at their places.
  await page.getByRole('button', { name: 'Columns' }).click();
  const columns = page.getByRole('dialog', { name: 'Columns' });
  await columns
    .getByLabel('Add a column')
    .selectOption({ label: 'First name' });
  await columns.getByRole('button', { name: 'Done' }).click();
  await expect.poll(() => bodies.length).toBe(1);
  expect(bodies[0].cursor).toBeTruthy();
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(rows(page)).toHaveCount(5);
  expect(bodies[1]).toMatchObject({ page: 2, cursor: bodies[0].cursor });
});

test('a slow old search does not change the place in time of a new one', async ({
  page,
}) => {
  await openPage(page);
  const bodies = watchSearches(page);
  const header = page.getByRole('columnheader', { name: 'Full name' });
  const slow = await hold(page, ROWS);
  await header.getByRole('button').click();
  await slow.started;
  await header.getByRole('button').click();
  await expect(rows(page).first()).toContainText('Namez');
  await slow.release();
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(rows(page)).toHaveCount(5);
  // Each new search asks for a new place in time, and page 2 uses the one of page 1.
  expect(bodies.map(({ cursor }) => !!cursor)).toEqual([false, false, true]);
});

test('an old cursor gives a new search, and the page number stays in the range', async ({
  page,
}) => {
  await openPage(page);
  let expired = 0;
  await page.route(ROWS, (route) => {
    const body = route.request().postDataJSON();
    if (body.page !== 2) return route.fallback();
    if (body.cursor && !expired++)
      return route.fulfill({
        status: 410,
        json: { error: { code: 'search_expired', message: 'Search again.' } },
      });
    // The new search has only one page.
    return route.fulfill({
      json: { rows: [], total: 20, exact: true, cursor: 'new' },
    });
  });
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(rows(page)).toHaveCount(25);
  await expect(page.getByText('1 to 25')).toBeVisible();
  expect(expired).toBe(1);
});

test('a person can count all records', async ({ page }) => {
  await page.route(ROWS, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), total: 25, exact: false },
    });
  });
  await signIn(page, 'support');
  await page.goto(PAGE);
  await total(page, '25\\+ people');
  await page.getByRole('button', { name: 'Count all' }).click();
  await total(page, '30 people');
});

test('a save after the save of a colleague shows a conflict', async ({
  page,
}) => {
  await openPage(page);
  const team = await prisma.team.findUniqueOrThrow({ where: { slug: SLUG } });
  const headers = { origin, 'x-account-id': team.id };
  const views = '/api/core/v1/views';
  const data = { name: 'Shared view', filters: {}, columns: ['full_name'] };
  const made = await page.request.post(views, { headers, data });
  const { id, version } = await made.json();
  await page.goto(`${PAGE}?view=${id}`);
  const menu = page.getByRole('button', { name: 'Shared view' });
  await expect(menu).toBeVisible();
  const other = await page.request.patch(`${views}/${id}`, {
    headers,
    data: { version, columns: ['title'] },
  });
  expect(other.status()).toBe(200);
  await menu.click();
  await page
    .getByRole('menuitem', { name: 'Save changes to this view' })
    .click();
  await expect(
    page.getByText('A colleague changed this view').first()
  ).toBeVisible();

  // Somebody else can also delete it first.
  await page.request.delete(`${views}/${id}`, { headers });
  await menu.click();
  await page.getByRole('menuitem', { name: 'Delete this view' }).click();
  const question = page.getByRole('alertdialog');
  await question.getByRole('button', { name: 'Delete' }).click();
  await expect(question).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Saved views' })).toBeVisible();
});

test('a person selects values in more than one filter without a dialog', async ({
  page,
}) => {
  await openPage(page);
  const panel = panelOf(page);
  const open = async (name: string) => {
    await panel.getByRole('button', { name, exact: true }).click();
    return panel.getByRole('group', { name, exact: true });
  };
  // The most used filters are there without a search for their name.
  const city = await open('City');
  const title = await open('Title');
  await city.getByRole('button', { name: /^Pune/ }).click();
  await total(page, '10 people');
  await city.getByRole('button', { name: /^Austin/ }).click();
  await total(page, '20 people');
  await title.getByRole('button', { name: /^CTO/ }).click();
  await total(page, '10 people');
  await expect(filters(page)).toContainText('City is Pune or Austin');
  await expect(page.getByRole('dialog')).toHaveCount(0);

  // The text that finds a value stays for the next value. It is not a value.
  const find = city.getByLabel('Values', { exact: true });
  await find.fill('mum');
  const mumbai = city.getByRole('button', { name: /^Mumbai/ });
  await mumbai.click();
  await expect(filters(page)).toContainText('City is Pune or Austin or Mumbai');
  await expect(find).toHaveValue('mum');
  await expect(city.getByRole('button', { name: 'Apply' })).toHaveCount(0);
  await mumbai.click();
  await find.fill('');
  await total(page, '10 people');

  // "Exclude" changes the search immediately, also after a reload.
  await title.getByLabel('Exclude these records').check();
  await expect(filters(page)).toContainText('Title not: is CTO');
  await title.getByLabel('Exclude these records').uncheck();
  await expect(filters(page)).toContainText('Title is CTO');

  // One field can have two conditions.
  await city.getByRole('button', { name: 'Add one more condition' }).click();
  await city.getByLabel('Condition').last().selectOption('starts_with');
  await city.getByLabel('Values', { exact: true }).last().fill('pu');
  await page.keyboard.press('Enter');
  await total(page, '5 people');
  await checkPage(page, 'search-filters');

  // The last value takes the filter away. "Clear all" also clears the panel.
  await title.getByRole('button', { name: /^CTO/ }).click();
  await total(page, '10 people');
  await page.getByRole('button', { name: 'Clear all' }).click();
  await total(page, '30 people');
  await expect(panel.locator('[aria-pressed=true]')).toHaveCount(0);

  await page.getByRole('button', { name: 'Hide filters' }).click();
  await expect(panel).toBeHidden();
  await page.getByRole('button', { name: 'Show filters' }).click();
  await expect(panel).toBeVisible();
});

test('the filters are above the results, and one button closes them', async ({
  page,
}) => {
  await openPage(page);
  const top = async (one: ReturnType<typeof panelOf>) =>
    (await one.boundingBox())!;
  const table = page.getByRole('table', { name: 'People' });
  const [filters, rows] = [await top(panelOf(page)), await top(table)];
  expect(filters.y + filters.height).toBeLessThan(rows.y);
  // A part of the results stays on the screen.
  expect(rows.y).toBeLessThan(page.viewportSize()!.height);
  await page.getByRole('button', { name: 'Hide filters' }).click();
  await expect(panelOf(page)).toBeHidden();
  expect((await top(table)).y).toBeLessThan(rows.y);
  await page.getByRole('button', { name: 'Show filters' }).click();
  await expect(panelOf(page)).toBeVisible();
});

test('a phone opens the filters above the results', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await openPage(page);
  await expect(panelOf(page)).toBeHidden();
  const city = await addFilter(page, 'City');
  await city.getByRole('button', { name: /^Pune/ }).click();
  await total(page, '10 people');
  await checkPage(page, 'search-filters-phone');
  // A filter with a long text does not make the page wider than the phone.
  const more = city.locator('button[aria-pressed=false]');
  for (let left = Math.min(await more.count(), 4); left > 0; left--)
    await more.first().click();
  await checkPage(page, 'search-filters-phone-long');
  for (const one of (
    await city.locator('button[aria-pressed=true]').allInnerTexts()
  ).filter((text) => !text.startsWith('Pune')))
    await city
      .getByRole('button', { name: one.split('\n')[0], pressed: true })
      .click();
  await total(page, '10 people');
  await page.setViewportSize({ width: 390, height: 800 });
  await page.getByRole('button', { name: 'See the results' }).click();
  await expect(panelOf(page)).toBeHidden();
  await expect(filters(page)).toContainText('City is Pune');
  await expect(
    page.getByRole('status').filter({ hasText: /^10 people$/ })
  ).toBeFocused();
});

test('a filter names a wrong value', async ({ page }) => {
  await page.route('**/api/core/v1/search/person/counts', (route) =>
    route.abort()
  );
  await openPage(page);
  const dialog = await addFilter(page, 'Employees');
  await dialog.getByLabel('Condition').selectOption({ label: 'is between' });
  const apply = dialog.getByRole('button', { name: 'Apply' });
  await dialog.getByLabel('From').fill('1,000');
  await apply.click();
  await expect(dialog.getByRole('alert')).toContainText('only digits');
  await dialog.getByLabel('From').fill('1000');
  await dialog.getByLabel('To').fill('200');
  await apply.click();
  await expect(dialog.getByRole('alert')).toContainText('higher');

  // Yes and No are there without the counts.
  const founder = await addFilter(page, 'Founder');
  await founder.getByRole('button', { name: /^Yes/ }).click();
  await expect(filters(page)).toContainText('Founder is Yes');
});

test('a person can search with only the keyboard', async ({ page }) => {
  await openPage(page);
  const bodies = watchSearches(page);
  const add = page.getByRole('button', { name: 'Add filter' });
  await tabTo(page, page.getByLabel('Describe who you want'));
  await page.keyboard.type('CTOs in Pune');
  await page.keyboard.press('Enter');
  const show = page.getByRole('button', { name: 'Show results' });
  await tabTo(page, show);
  // The filters of a sentence do not start a search.
  expect(bodies).toHaveLength(0);
  await page.keyboard.press('Enter');
  await total(page, '5 people');
  await expect(
    page.getByRole('status').filter({ hasText: /^5 people$/ })
  ).toBeFocused();

  // From the result back to the filters.
  await add.focus();
  await page.keyboard.press('Enter');
  await expect(panelOf(page).getByLabel('Find a filter')).toBeFocused();
  await page.keyboard.type('City');
  await page.keyboard.press('Enter');
  // Enter opens the first filter with this name.
  const values = panelOf(page).getByLabel('Values', { exact: true });
  await expect(values).toBeFocused();
  await page.keyboard.type('Mumbai');
  await page.keyboard.press('Enter');
  await expect(filters(page)).toContainText('City is Pune or Mumbai');
  await total(page, '10 people');

  // The focus stays near the filters when its button goes away.
  await tabTo(
    page,
    filters(page).getByRole('button', { name: /^Remove.*Mumbai/ }),
    'Shift+Tab'
  );
  await page.keyboard.press('Enter');
  await expect(add).toBeFocused();
  await total(page, '15 people');
  await tabTo(page, page.getByRole('button', { name: 'Clear all' }));
  await page.keyboard.press('Enter');
  await expect(add).toBeFocused();
  await total(page, '30 people');
});

test('a hidden field has no counts, and an extension has only "is known"', async ({
  page,
}) => {
  await page.route('**/api/core/v1/search/person/fields', async (route) => {
    const response = await route.fetch();
    const fields: { key: string }[] = await response.json();
    await route.fulfill({
      response,
      json: fields.map((field) =>
        field.key === 'city'
          ? { ...field, visible: false }
          : field.key === 'work_phone_extension'
            ? { ...field, operators: ['known', 'unknown'] }
            : field
      ),
    });
  });
  let counts = 0;
  await page.route('**/api/core/v1/search/person/counts', (route) => {
    counts += 1;
    return route.fallback();
  });
  await openPage(page);
  const dialog = await addFilter(page, 'City');
  await dialog.getByLabel('Values', { exact: true }).fill('Pune');
  await page.waitForTimeout(500);
  expect(counts).toBe(0);
  await dialog.getByRole('button', { name: 'Apply' }).click();
  await total(page, '10 people');

  const extension = await addFilter(page, 'Work direct phone extension');
  await expect(extension.getByLabel('Condition').locator('option')).toHaveText([
    'is known',
    'is not known',
  ]);
  await expect(extension.getByLabel('Values', { exact: true })).toHaveCount(0);
  await extension.getByRole('button', { name: 'Apply' }).click();
  await total(page, '0 people');
  expect(counts).toBe(0);
});
