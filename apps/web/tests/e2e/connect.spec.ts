/* An assistant asks for access with OAuth, and a person decides. With the real core service. */
import { createHash, randomBytes } from 'node:crypto';
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { checkPage, seriousIssues, tabTo } from './support/page-checks';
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

const SLUG = 'connect-team';
const BACK = 'https://assistant.example/back';
// A proxy sends these paths to the core service. The tests have no proxy.
const CORE = `http://127.0.0.1:${process.env.E2E_CORE_PORT}`;
let teamId: string;
test.beforeAll(async () => {
  const make = (slug: string, name: string) =>
    prisma.team.upsert({
      where: { slug },
      create: { name, slug },
      update: {},
    });
  teamId = (await make(SLUG, 'Connect team')).id;
  const other = await make('a-connect-team', 'A different team');
  for (const [team, role, member] of [
    [teamId, 'operations', 'OWNER'],
    [teamId, 'support', 'ADMIN'],
    [teamId, 'finance', 'MEMBER'],
    [other.id, 'operations', 'ADMIN'],
  ] as const)
    await prisma.teamMember.create({
      data: { teamId: team, userId: ids[role], role: member },
    });
});

const start = async () => {
  const verifier = randomBytes(32).toString('base64url');
  const made = await fetch(`${CORE}/oauth/register`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ client_name: 'Helper', redirect_uris: [BACK] }),
  });
  const client = (await made.json()).client_id as string;
  const query = new URLSearchParams({
    client_id: client,
    response_type: 'code',
    redirect_uri: BACK,
    state: 'my-state',
    code_challenge: createHash('sha256').update(verifier).digest('base64url'),
    code_challenge_method: 'S256',
  });
  const answer = await fetch(`${CORE}/oauth/authorize?${query}`, {
    redirect: 'manual',
  });
  const url = answer.headers.get('location') as string;
  expect(url).toContain(`${origin}/connect?request=`);
  return { client, verifier, url };
};
type Started = Awaited<ReturnType<typeof start>>;

/** The page of the assistant. It gives the values of the answer. */
const answerOf = async (page: Page, act: () => Promise<unknown>) => {
  await page.route('https://assistant.example/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: 'Done' })
  );
  await act();
  await page.waitForURL(/^https:\/\/assistant\.example\/back/);
  return Object.fromEntries(new URL(page.url()).searchParams);
};
const tokenOf = async ({ client, verifier }: Started, code: string) => {
  const answer = await fetch(`${CORE}/oauth/token`, {
    method: 'POST',
    body: new URLSearchParams({
      grant_type: 'authorization_code',
      client_id: client,
      code,
      code_verifier: verifier,
      redirect_uri: BACK,
    }),
  });
  expect(answer.status).toBe(200);
  return (await answer.json()).access_token as string;
};
const mcp = async (token: string) =>
  (
    await fetch(`${CORE}/mcp`, {
      method: 'POST',
      headers: {
        authorization: `Bearer ${token}`,
        accept: 'application/json, text/event-stream',
        'content-type': 'application/json',
      },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }),
    })
  ).status;
const allow = (page: Page) => page.getByRole('button', { name: 'Allow' });

test('the owner allows an assistant, and removes it later', async ({
  page,
}) => {
  test.setTimeout(90_000);
  const started = await start();
  await signIn(page, 'operations');
  await page.goto(started.url);
  await expect(page.getByText('Helper', { exact: true })).toBeVisible();
  await expect(page.getByText('https://assistant.example')).toBeVisible();
  await expect(page.getByText('We did not examine')).toBeVisible();
  await checkPage(page, 'connect');

  await page.getByLabel('Team').selectOption('Connect team');
  const search = page.getByLabel(/^Search/);
  await search.uncheck();
  await allow(page).click();
  await expect(page.getByText('Select a minimum of one right.')).toBeVisible();
  await search.check();
  await expect(page.getByLabel('Credits each day')).toBeHidden();
  await page.getByLabel(/^Reveal contact values/).check();
  await page.getByLabel('Credits each day').fill('many');
  await allow(page).click();
  await expect(page.getByLabel('Credits each day')).toHaveAttribute(
    'aria-invalid',
    'true'
  );
  await page.getByLabel('Credits each day').fill('25');
  const answer = await answerOf(page, () => allow(page).click());
  expect(answer).toMatchObject({ state: 'my-state', iss: `${origin}/oauth` });
  const token = await tokenOf(started, answer.code);
  expect(await mcp(token)).toBe(200);

  await page.goto(`/teams/${SLUG}/api-keys`);
  const row = rowsOf(page, 'API Keys').filter({ hasText: 'Helper' });
  await expect(row).toContainText('Connection');
  await expect(row).toContainText('25');
  await row.getByRole('button', { name: /^Revoke/ }).click();
  await page.getByRole('button', { name: 'Remove connection' }).click();
  // The open dialog also hides the list, so the message shows the end of the removal.
  await expect(page.getByText('The connection is removed.')).toBeVisible();
  await expect(row).toBeHidden();
  expect(await mcp(token)).toBe(401);
});

test('an admin cannot give credits, and can refuse', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  const { url } = await start();
  await signIn(page, 'support');
  await page.goto(url);
  // Only the teams where this person is an owner or an admin.
  await expect(page.getByLabel('Team').locator('option')).toHaveText([
    'Connect team',
  ]);
  await page.getByLabel(/^Reveal contact values/).check();
  await expect(page.getByText('Only the owner can let')).toBeVisible();
  await expect(page.getByLabel('Credits each day')).toBeHidden();
  expect(await seriousIssues(page)).toEqual([]);
  const wide = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(wide).toBe(false);
  const answer = await answerOf(page, () =>
    page.getByRole('button', { name: 'Refuse' }).click()
  );
  expect(answer).toMatchObject({ error: 'access_denied', state: 'my-state' });
  // One decision for each request.
  await page.goto(url);
  await expect(page.getByText('This request has ended')).toBeVisible();
});

test('a member cannot allow an assistant', async ({ page }) => {
  const { url } = await start();
  await signIn(page, 'finance');
  await page.goto(url);
  await expect(page.getByText('Only an owner or an admin')).toBeVisible();
  await expect(allow(page)).toBeHidden();
  await expect(page.getByRole('button', { name: 'Refuse' })).toBeVisible();
});

test('the page works with the keyboard', async ({ page }) => {
  const started = await start();
  await signIn(page, 'support');
  await page.goto(started.url);
  await tabTo(page, allow(page));
  const answer = await answerOf(page, () => page.keyboard.press('Enter'));
  expect(await mcp(await tokenOf(started, answer.code))).toBe(200);
});

test('without a session, the request waits for the sign-in', async ({
  page,
}) => {
  const { url } = await start();
  await page.goto(url);
  await page.waitForURL(/\/auth\/login/);
  const { pathname, search } = new URL(url);
  expect(new URL(page.url()).searchParams.get('callbackUrl')).toBe(
    pathname + search
  );
});
