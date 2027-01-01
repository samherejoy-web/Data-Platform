/* The API keys of a team and the list audit, with the real core service. */
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { checkPage, seriousIssues } from './support/page-checks';
import {
  ids,
  origin,
  rowsOf,
  signIn,
  staffTest as test,
  startAdmin,
} from './support/staff';

test.use({ actionTimeout: 10_000 });
startAdmin();

const SLUG = 'keys-team';
let teamId: string;
// After a failure, the next test gets new people. They also must be in the team.
test.beforeAll(async () => {
  const team = await prisma.team.upsert({
    where: { slug: SLUG },
    create: { name: 'Keys team', slug: SLUG },
    update: {},
  });
  teamId = team.id;
  for (const [role, member] of [
    ['operations', 'OWNER'],
    ['support', 'ADMIN'],
    ['finance', 'MEMBER'],
  ] as const)
    await prisma.teamMember.create({
      data: { teamId, userId: ids[role], role: member },
    });
});

test('the page has the address and the examples for an assistant', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await signIn(page, 'support');
  await page.goto(`/teams/${SLUG}/api-keys`);
  const address = `${origin}/mcp`;
  await expect(page.getByLabel('MCP address', { exact: true })).toHaveValue(
    address
  );
  const copied = async (label: string) => {
    await page.getByRole('button', { name: `Copy: ${label}` }).click();
    return page.evaluate(() => navigator.clipboard.readText());
  };
  expect(await copied('MCP address')).toBe(address);
  expect(await copied('Command for Claude Code, with a sign-in')).toBe(
    `claude mcp add --transport http contacts ${address}`
  );
  expect(await copied('Command for Claude Code, with a key')).toBe(
    `claude mcp add --transport http contacts ${address} --header "Authorization: Bearer YOUR_API_KEY"`
  );
  const settings = JSON.parse(
    await copied('Settings for assistants with an mcp.json file')
  );
  expect(settings.mcpServers.contacts).toEqual({
    url: address,
    headers: { Authorization: 'Bearer YOUR_API_KEY' },
  });
  await checkPage(page, 'api-keys-assistant');
});

const keys = (page: Page) => rowsOf(page, 'API Keys');
const makeKey = async (page: Page, name: string) => {
  await page.getByRole('button', { name: 'Create API Key' }).click();
  const dialog = page.getByRole('dialog', { name: 'New API Key' });
  await dialog.getByLabel('Name').fill(name);
  return dialog;
};

test('the owner makes a key, uses it, limits it and removes it', async ({
  page,
}) => {
  test.setTimeout(90_000);
  await signIn(page, 'operations');
  await page.goto(`/teams/${SLUG}/api-keys`);
  await expect(page.getByText("You haven't created any API")).toBeVisible();
  const dialog = await makeKey(page, '');
  await dialog.getByRole('button', { name: 'Create API Key' }).click();
  await expect(dialog.getByLabel('Name')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  await dialog.getByLabel('Name').fill('Sync job');
  await dialog.getByLabel(/^Reveal contact values/).check();
  await dialog.getByLabel('Credits each day').fill('25');
  await dialog.getByRole('button', { name: 'Create API Key' }).click();
  const token = await dialog
    .getByRole('textbox', { name: 'API Key' })
    .inputValue();
  expect(token.length).toBeGreaterThan(30);
  expect(await seriousIssues(page)).toEqual([]);
  await dialog.getByRole('button', { name: 'Close' }).first().click();
  await expect(keys(page)).toHaveCount(1);
  await expect(keys(page).first()).toContainText('Sync job');
  await expect(keys(page).first()).toContainText('25');
  // The page never shows the full key again.
  await page.reload();
  await expect(keys(page)).toHaveCount(1);
  expect(await page.content()).not.toContain(token);
  await checkPage(page, 'api-keys-list');

  // The key works at the core service, and its call is in the list.
  const answer = await page.request.get(
    `http://127.0.0.1:${process.env.E2E_CORE_PORT}/api/v1/credits`,
    { headers: { authorization: `Bearer ${token}` } }
  );
  expect(answer.status(), await answer.text()).toBe(200);
  await page.getByRole('button', { name: /^Calls.*Sync job/ }).click();
  await expect(rowsOf(page, 'Calls')).toHaveCount(1);
  await expect(rowsOf(page, 'Calls')).not.toContainText('New address');
  await page.keyboard.press('Escape');

  // A second address of the key gives an alert.
  await expect(keys(page).first()).not.toContainText('New address');
  const moved = await page.request.get(
    `http://127.0.0.1:${process.env.E2E_CORE_PORT}/api/v1/credits`,
    {
      headers: {
        authorization: `Bearer ${token}`,
        'x-forwarded-for': '203.0.113.9',
      },
    }
  );
  expect(moved.status()).toBe(200);
  await page.reload();
  await expect(keys(page).first()).toContainText('New address');
  await checkPage(page, 'api-keys-new-address');
  await page.getByRole('button', { name: /^Calls.*Sync job/ }).click();
  await expect(rowsOf(page, 'Calls')).toHaveCount(2);
  await expect(rowsOf(page, 'Calls').first()).toContainText('New address');
  expect(await seriousIssues(page)).toEqual([]);
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: /^Limit.*Sync job/ }).click();
  const limit = page.getByRole('dialog', { name: 'Limit of Sync job' });
  await limit.getByLabel('Credits each day').fill('1.5');
  await limit.getByRole('button', { name: 'Save the limit' }).click();
  await expect(limit.getByText(/whole number/)).toBeVisible();
  await limit.getByLabel('Credits each day').fill('');
  await limit.getByRole('button', { name: 'Save the limit' }).click();
  await expect(keys(page).first()).toContainText('None');

  await page.getByRole('button', { name: /^Revoke.*Sync job/ }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Revoke API Key' })
    .click();
  await expect(page.getByText("You haven't created any API")).toBeVisible();
  const refused = await page.request.get(
    `http://127.0.0.1:${process.env.E2E_CORE_PORT}/api/v1/credits`,
    { headers: { authorization: `Bearer ${token}` } }
  );
  expect(refused.status()).toBe(401);
});

test('an admin makes a key without credits, and a member has no keys', async ({
  page,
}) => {
  await signIn(page, 'support');
  await page.goto(`/teams/${SLUG}/api-keys`);
  const dialog = await makeKey(page, 'Read only');
  await expect(dialog.getByText(/Only the owner can let/)).toBeVisible();
  await expect(dialog.getByLabel('Credits each day')).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Create API Key' }).click();
  await expect(dialog.getByRole('textbox', { name: 'API Key' })).toBeVisible();
  await page.context().clearCookies();
  await signIn(page, 'finance');
  const refused = await page.request.get('/api/core/v1/api-keys', {
    headers: { origin, 'x-account-id': teamId },
  });
  expect(refused.status()).toBe(403);
});

test('a person audits a list, reads the report and deletes it', async ({
  page,
}) => {
  test.setTimeout(120_000);
  await signIn(page, 'finance');
  await page.goto(`/teams/${SLUG}/list-audit`);
  await expect(page.getByText('There are no audits')).toBeVisible();
  await checkPage(page, 'list-audit');
  const send = async (name: string, text: string) => {
    await page
      .getByLabel('File', { exact: true })
      .setInputFiles({ name, mimeType: 'text/csv', buffer: Buffer.from(text) });
    await page.getByRole('button', { name: 'Send the file' }).click();
  };
  await send('list.pdf', 'x');
  await expect(page.getByText(/Select a CSV or XLSX/)).toBeVisible();
  await send(
    'list.csv',
    [
      'Email,Name,Country',
      'asha@list.example,Asha Rao,India',
      'asha@list.example,Asha Rao,India',
      'no address,Ben Roy,India',
    ].join('\n')
  );
  const columns = rowsOf(page, 'Columns of the file');
  await expect(columns).toHaveCount(3, { timeout: 30_000 });
  await expect(page.getByLabel('Field of Email')).toHaveValue('primary_email');
  await checkPage(page, 'list-audit-columns');
  await page.getByLabel('Field of Email').selectOption('');
  await page.getByRole('button', { name: 'Start the audit' }).click();
  await expect(page.getByText(/Select the column with/)).toBeVisible();
  await page.getByLabel('Field of Email').selectOption('primary_email');
  await page.getByRole('button', { name: 'Start the audit' }).click();
  await expect(
    page.getByRole('heading', { name: 'Rows and email addresses' })
  ).toBeVisible({ timeout: 60_000 });
  const count = (name: string) =>
    page
      .locator('dl > div')
      .filter({ has: page.getByText(name, { exact: true }) })
      .first()
      .locator('dd');
  await expect(count('Rows')).toHaveText('3');
  await expect(count('Duplicates')).toHaveText('1');
  await expect(count('Not a correct form')).toHaveText('1');
  // The report has numbers only.
  await expect(page.getByRole('main')).not.toContainText('list.example');
  await checkPage(page, 'list-audit-report');

  await page.getByRole('button', { name: /^Delete/ }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Delete' })
    .click();
  await expect(page.getByText('There are no audits')).toBeVisible();
});
