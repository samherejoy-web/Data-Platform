/* The import of a file with the real core service, its worker and the real storage. */
import { type Page, expect } from '@playwright/test';
import { checkPage, seriousIssues } from '../support/page-checks';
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

test('a file goes through mapping, dry run, import and undo', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await signIn(page, 'operations');
  await page.goto('/admin/imports');
  await expect(page.getByText('No imports yet')).toBeVisible();
  await checkPage(page, 'imports-empty');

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
  await expect(rowsOf(page, 'Imports')).toContainText('Undone');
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
  await page.getByRole('button', { name: 'Save and check' }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'Someone changed this import'
  );
  await page.getByRole('button', { name: 'Reload' }).click();
  await expect(use(page, 'Note')).toHaveValue('ignore');
});

test('a file that is not readable shows the reason', async ({ page }) => {
  await signIn(page, 'operations');
  await upload(page, 'broken.xlsx', 'this is not a workbook');
  await status(page, 'Failed');
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'The server cannot read this file'
  );
});
