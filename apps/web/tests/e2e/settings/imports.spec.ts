/* The import of a file with the real core service, its worker and the real storage. */
import { type Page, expect } from '@playwright/test';
import { checkPage, seriousIssues, tabTo } from '../support/page-checks';
import {
  core,
  origin,
  rowsOf,
  signIn,
  staffTest as test,
  startAdmin,
} from '../support/staff';

startAdmin();

const people = [
  'First Name,Last Name,Company,Email,Work Mail,Joined,Note',
  'Asha,Rao,Acme Tools,asha.rao@acme-tools.example,,05/12/2025,a',
  'Ravi,Shah,Acme Tools,ravi.shah@acme-tools.example,,06/12/2025,b',
  'Asha,Rao,Acme Tools,asha.rao@acme-tools.example,,05/12/2025,c',
  ',,,,,,d',
].join('\n');

const upload = async (page: Page, name: string, text: string) => {
  await page.goto('/admin/imports');
  await page.getByRole('button', { name: 'New import' }).click();
  const dialog = page.getByRole('dialog', { name: 'New import' });
  await dialog
    .getByLabel('File')
    .setInputFiles({ name, mimeType: 'text/csv', buffer: Buffer.from(text) });
  await dialog.getByLabel('Source name').fill('Test partner');
  await dialog.getByRole('button', { name: 'Upload' }).click();
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
};
const status = (page: Page, text: string) =>
  expect(
    page.getByRole('main').getByRole('status').filter({ hasText: text })
  ).toBeVisible({ timeout: 20_000 });
const row = (page: Page, header: string) =>
  rowsOf(page, 'Columns of the file').filter({
    has: page.locator('td:first-child').getByText(header, { exact: true }),
  });
const use = (page: Page, header: string) =>
  row(page, header).getByLabel(/^Use of column/);
const field = (page: Page, header: string) =>
  row(page, header).getByLabel(/^Field for column/);
const count = (page: Page, name: string) =>
  page
    .getByRole('term')
    .filter({ hasText: name })
    .locator('xpath=following-sibling::dd');

/** The page loads its data again on a focus, but not in the first seconds. */
const focusTab = async (page: Page) => {
  await expect(async () => {
    const loaded = page.waitForResponse(
      (answer) =>
        answer.request().method() === 'GET' &&
        /\/imports\/[^/]+$/.test(answer.url()),
      { timeout: 1000 }
    );
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await (await loaded).finished();
  }).toPass();
  await page.waitForTimeout(200);
};

test('a file goes through mapping, dry run, import and undo', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await signIn(page, 'operations');
  // Other test files can use the same database, so the empty list comes from the test.
  const list = `**${core}/imports`;
  await page.route(list, (route) => route.fulfill({ json: [] }));
  await page.goto('/admin/imports');
  await expect(page.getByText('No imports yet')).toBeVisible();
  await checkPage(page, 'imports-empty');
  await page.unroute(list);

  // The dialog needs a file and a name.
  await page.getByRole('button', { name: 'New import' }).click();
  const dialog = page.getByRole('dialog', { name: 'New import' });
  await dialog.getByRole('button', { name: 'Upload' }).click();
  await expect(dialog.getByLabel('File')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  expect(await seriousIssues(page)).toEqual([]);
  await page.keyboard.press('Escape');

  // The first try of a part fails, and the page sends it again.
  let faults = 1;
  await page.route('**/parts/1', (route) =>
    faults-- > 0 ? route.abort() : route.fallback()
  );
  await upload(page, 'people.csv', people);
  expect(faults).toBeLessThan(0);
  await status(page, 'Needs a mapping');

  await expect(page.getByRole('main')).toContainText('Omar Operations');

  // Header, example, suggestion and score of a column.
  await expect(row(page, 'First Name')).toContainText('Asha');
  await expect(row(page, 'First Name')).toContainText(
    /Suggestion: First name \(score \d+\)/
  );
  await expect(field(page, 'First Name')).toHaveValue('first_name');
  await expect(field(page, 'Email')).toHaveValue('primary_email');
  const dryRun = page.getByRole('button', { name: 'Dry run' });

  // Two columns with one field are a conflict, and the dry run stays off.
  await use(page, 'Work Mail').selectOption('map');
  await field(page, 'Work Mail').selectOption('primary_email');
  for (const name of ['Joined', 'Note', 'Company']) {
    if ((await use(page, name).inputValue()) === 'undecided')
      await use(page, name).selectOption(name === 'Company' ? 'map' : 'ignore');
  }
  if ((await field(page, 'Company').inputValue()) === '')
    await field(page, 'Company').selectOption('company_name');
  const save = page.getByRole('button', { name: 'Save and check' });
  await save.click();
  await expect(row(page, 'Work Mail')).toContainText(
    'Columns 4 and 5 select the same field'
  );
  await expect(row(page, 'Email').first()).toContainText('select the same');
  await expect(field(page, 'Work Mail')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  await expect(dryRun).toBeDisabled();
  await checkPage(page, 'import-mapping');

  await use(page, 'Work Mail').selectOption('ignore');
  await expect(dryRun).toBeDisabled();
  await save.click();
  await expect(dryRun).toBeEnabled();
  await dryRun.click();
  await status(page, 'Ready to start');
  await expect(count(page, 'Rows read')).toHaveText('4');
  await expect(count(page, 'New records')).toHaveText('2');
  await checkPage(page, 'import-ready');

  await page.getByRole('button', { name: 'Start the import' }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Start' })
    .click();
  await status(page, 'Complete');
  await expect(count(page, 'Rows read')).toHaveText('4');
  await expect(count(page, 'New records')).toHaveText('2');
  await expect(count(page, 'Joined with a record')).toHaveText('1');
  await expect(count(page, 'Rejected')).toHaveText('1');
  await expect(rowsOf(page, 'Rows without a record')).toContainText('5');
  await checkPage(page, 'import-done');

  await page.getByRole('button', { name: 'Undo the import' }).click();
  const question = page.getByRole('alertdialog');
  await question.getByRole('button', { name: 'Undo' }).click();
  await expect(question.getByLabel('Reason')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  await question.getByLabel('Reason').fill('The wrong file');
  await question.getByRole('button', { name: 'Undo' }).click();
  await status(page, 'Undone');

  await page.getByRole('link', { name: 'All imports' }).click();
  // The newest import is first.
  await expect(rowsOf(page, 'Imports').first()).toContainText('Undone');
  await checkPage(page, 'imports');
});

test('a second file with the same header has the saved mapping', async ({
  page,
}) => {
  await signIn(page, 'superadmin');
  await upload(page, 'more.csv', people);
  await status(page, 'Needs a mapping');
  await expect(use(page, 'Work Mail')).toHaveValue('ignore');
  await expect(page.getByRole('button', { name: 'Dry run' })).toBeEnabled();

  // A colleague saves first. The page asks for a reload.
  const id = page.url().split('/').pop();
  const now = await (await page.request.get(`${core}/imports/${id}`)).json();
  const other = await page.request.put(`${core}/imports/${id}/mapping`, {
    headers: { origin },
    data: { version: now.version, mapping: now.mapping },
  });
  expect(other.status()).toBe(200);
  await use(page, 'Note').selectOption('undecided');
  // The person comes back to the tab, so the page loads the import again.
  await focusTab(page);
  await page.getByRole('button', { name: 'Save and check' }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'Someone changed this import'
  );
  await page.getByRole('button', { name: 'Reload' }).click();
  await expect(use(page, 'Note')).toHaveValue('ignore');
});

test('the page shows the mapping of a colleague before the next step', async ({
  page,
}) => {
  await signIn(page, 'superadmin');
  await upload(page, 'third.csv', people);
  await status(page, 'Needs a mapping');
  await expect(use(page, 'Note')).toHaveValue('ignore');
  const id = page.url().split('/').pop();
  const now = await (await page.request.get(`${core}/imports/${id}`)).json();
  const mapping = now.mapping.map((item: { position: number }) =>
    item.position === 6 ? { ...item, action: 'undecided' } : item
  );
  const other = await page.request.put(`${core}/imports/${id}/mapping`, {
    headers: { origin },
    data: { version: now.version, mapping },
  });
  expect(other.status()).toBe(200);
  await focusTab(page);
  await expect(use(page, 'Note')).toHaveValue('undecided');
  await expect(page.getByRole('button', { name: 'Dry run' })).toBeDisabled();

  // A link in the application asks before it removes the changes.
  await use(page, 'Note').selectOption('ignore');
  let questions = 0;
  page.on('dialog', (question) =>
    questions++ ? question.accept() : question.dismiss()
  );
  const link = page.getByRole('link', { name: 'All imports' });
  await link.click();
  await expect.poll(() => questions).toBe(1);
  await expect(use(page, 'Note')).toHaveValue('ignore');
  await link.click();
  await expect(page.getByRole('heading', { name: 'Imports' })).toBeVisible();
  expect(questions).toBe(2);
});

test('a file that is not readable shows the reason', async ({ page }) => {
  await signIn(page, 'operations');
  await upload(page, 'broken.xlsx', 'this is not a workbook');
  await status(page, 'Failed');
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'The server cannot read this file'
  );
});

// The next tests give the answers of the server, because its faults are not easy to make.

const ID = '11111111-1111-4111-8111-111111111111';
const batchOf = (more: object) => ({
  id: ID,
  filename: 'large.csv',
  size_bytes: 1000,
  table_name: null,
  source_name: 'Test partner',
  source_class: 'not_classified',
  source_date: null,
  priority: 50,
  status: 'failed',
  dry_counts: null,
  counts: null,
  error_code: null,
  version: 3,
  created_by: 'nobody',
  created_at: '2026-12-26T10:00:00Z',
  finished_at: null,
  columns: [],
  fields: [],
  mapping: [],
  problems: {},
  dry_run_current: false,
  ...more,
});
const BATCH = `**${core}/imports/${ID}`;

test('an import that stopped before its first rows can continue', async ({
  page,
}) => {
  let batch = batchOf({ error_code: 'no_space' });
  await page.route(BATCH, (route) => route.fulfill({ json: batch }));
  await page.route(`${BATCH}/complete`, (route) => {
    batch = batchOf({ status: 'profiling' });
    return route.fulfill({ json: batch });
  });
  await signIn(page, 'operations');
  await page.goto(`/admin/imports/${ID}`);
  await status(page, 'Failed');
  await page.getByRole('button', { name: 'Try again' }).click();
  await status(page, 'Reads the file');
});

test('the list of the rejected rows is complete after the import', async ({
  page,
}) => {
  const counts = { read: 9, created: 9, merged: 0, quarantined: 0 };
  let rejected = 1;
  await page.route(BATCH, (route) =>
    route.fulfill({
      json: batchOf({
        status: rejected === 1 ? 'running' : 'done',
        counts: { ...counts, rejected },
      }),
    })
  );
  await page.route(`${BATCH}/rejects?*`, (route) =>
    route.fulfill({
      json: Array.from({ length: rejected }, (_, i) => ({
        row_number: i + 1,
        kind: 'rejected',
        reason: 'junk',
      })),
    })
  );
  await signIn(page, 'operations');
  await page.goto(`/admin/imports/${ID}`);
  await status(page, 'Import runs');
  await expect(count(page, 'Rejected')).toHaveText('1');
  await page.waitForTimeout(500);
  rejected = 3;
  await status(page, 'Complete');
  await expect(rowsOf(page, 'Rows without a record')).toHaveCount(3);
});

test('the dry run warns about the people without a market', async ({
  page,
}) => {
  const counts = {
    read: 9,
    created: 9,
    merged: 0,
    rejected: 0,
    quarantined: 0,
  };
  let more: object = { no_market: 4 };
  await page.route(BATCH, (route) =>
    route.fulfill({
      json: batchOf({
        status: 'ready',
        dry_run_current: true,
        dry_counts: { ...counts, ...more },
      }),
    })
  );
  await signIn(page, 'operations');
  await page.goto(`/admin/imports/${ID}`);
  const warning = page.getByText('have no country that we can read');
  await expect(warning).toContainText('4 rows');
  // An old import has no such count.
  more = {};
  await page.reload();
  await expect(count(page, 'Rows read')).toHaveText('9');
  await expect(warning).toBeHidden();
});

/** The answers for an upload with one part. `sent` has the requests. */
const fakeUpload = async (page: Page) => {
  const sent: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== 'GET' && path.startsWith(`${core}/imports`))
      sent.push(path.replace(`${core}/imports`, '').replace(`/${ID}`, ''));
  });
  await page.route(`**${core}/imports`, (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({
          status: 201,
          json: { ...batchOf({ status: 'uploading' }), part_bytes: 1_000_000 },
        })
      : route.fulfill({ json: [] })
  );
  await page.route(BATCH, (route) =>
    route.fulfill({ json: batchOf({ status: 'profiling' }) })
  );
  return sent;
};
const startUpload = async (page: Page) => {
  await page.goto('/admin');
  await page.getByRole('link', { name: 'Imports' }).first().click();
  await page.getByRole('button', { name: 'New import' }).click();
  const dialog = page.getByRole('dialog', { name: 'New import' });
  await dialog.getByLabel('File').setInputFiles({
    name: 'large.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(people),
  });
  await dialog.getByLabel('Source name').fill('Test partner');
  return dialog;
};

test('an upload continues with the same import after a fault', async ({
  page,
}) => {
  const sent = await fakeUpload(page);
  await page.route(`${BATCH}/parts/1`, (route) =>
    route.fulfill({ status: 204 })
  );
  let faults = 1;
  await page.route(`${BATCH}/complete`, (route) =>
    faults-- > 0
      ? route.fulfill({
          status: 403,
          json: { error: { code: 'forbidden', message: 'Not now' } },
        })
      : route.fulfill({ json: batchOf({ status: 'profiling' }) })
  );
  await signIn(page, 'operations');
  const dialog = await startUpload(page);

  await dialog.getByRole('button', { name: 'Upload' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Not now');
  await expect(dialog.getByRole('alert')).toContainText('continue');
  await dialog.getByRole('button', { name: 'Upload' }).click();
  await status(page, 'Reads the file');
  expect(sent).toEqual(['', '/parts/1', '/complete', '/complete']);
});

test('an empty priority is not 0', async ({ page }) => {
  const sent = await fakeUpload(page);
  await signIn(page, 'operations');
  const dialog = await startUpload(page);
  const priority = dialog.getByLabel('Priority');
  await priority.fill('');
  await dialog.getByRole('button', { name: 'Upload' }).click();
  await expect(priority).toHaveAttribute('aria-invalid', 'true');
  expect(sent).toEqual([]);
});

test('the upload stops when the person goes back', async ({ page }) => {
  const sent = await fakeUpload(page);
  let release = () => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  await page.route(`${BATCH}/parts/1`, async (route) => {
    await gate;
    // The page can stop the request before this answer.
    await route.fulfill({ status: 204 }).catch(() => undefined);
  });
  await page.route(`${BATCH}/complete`, (route) =>
    route.fulfill({ json: batchOf({ status: 'profiling' }) })
  );
  await signIn(page, 'operations');
  const dialog = await startUpload(page);
  await dialog.getByRole('button', { name: 'Upload' }).click();
  await expect.poll(() => sent).toContain('/parts/1');
  await page.goBack();
  await expect(page).toHaveURL(/\/admin$/);
  // The address changes before the page does.
  await expect(dialog).toHaveCount(0);
  release();
  await page.waitForTimeout(500);
  expect(sent).not.toContain('/complete');
  await expect(page).toHaveURL(/\/admin$/);
});

test('a person can upload a file with only the keyboard', async ({ page }) => {
  await fakeUpload(page);
  await page.route(`${BATCH}/parts/1`, (route) =>
    route.fulfill({ status: 204 })
  );
  await page.route(`${BATCH}/complete`, (route) =>
    route.fulfill({ json: batchOf({ status: 'profiling' }) })
  );
  await signIn(page, 'operations');
  await page.goto('/admin/imports');
  await tabTo(page, page.getByRole('button', { name: 'New import' }));
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'New import' });
  // The dialog of the computer selects the file, and a test cannot use its keys.
  await dialog.getByLabel('File').setInputFiles({
    name: 'large.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(people),
  });
  await tabTo(page, dialog.getByLabel('Source name'));
  await page.keyboard.type('Test partner');
  await tabTo(page, dialog.getByRole('button', { name: 'Upload' }));
  await page.keyboard.press('Enter');
  await status(page, 'Reads the file');
});
