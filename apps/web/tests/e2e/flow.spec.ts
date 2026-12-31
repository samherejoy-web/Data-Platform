import http from 'node:http';
import { type Page, expect, test } from '@playwright/test';
import { linkFromMail } from './support/mail';

// The later tests use the account of the first test.
test.describe.configure({ mode: 'serial' });

const owner = {
  name: 'Olivia Owner',
  email: `owner-${Date.now()}@company.example`,
  password: 'a-long-password',
};
const guest = {
  name: 'Gary Guest',
  email: `guest-${Date.now()}@company.example`,
  password: 'b-long-password',
};

const signIn = async (page: Page, user: typeof owner) => {
  await page.getByPlaceholder('Email').fill(user.email);
  await page.getByPlaceholder('Password').fill(user.password);
  await page.getByRole('button', { name: 'Sign in' }).click();
};

const signOut = async (page: Page, user: typeof owner) => {
  await page.locator('button').filter({ hasText: user.name }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(page.getByText('Welcome back', { exact: true })).toBeVisible();
};

test('sign up, confirm, make a team, invite, sign out and sign in', async ({
  page,
  browser,
}) => {
  await page.goto('/');
  await expect(page).toHaveURL(/\/auth\/login/);

  await page.goto('/auth/join');
  await page.getByPlaceholder('Your Name').fill(owner.name);
  await page.getByPlaceholder('Team Name').fill('First Team');
  await page.getByPlaceholder('name@company.example').fill(owner.email);
  await page.getByPlaceholder('Password').fill(owner.password);
  await page.getByRole('button', { name: 'Create Account' }).click();
  await expect(
    page.getByRole('heading', { name: 'Confirm your email' })
  ).toBeVisible();

  // Without the confirmation, the sign-in fails.
  await page.goto('/auth/login');
  await signIn(page, owner);
  await expect(page.getByText('Confirm your email before')).toBeVisible();

  await page.goto(
    await linkFromMail(owner.email, /^Confirm your/, 'confirm-email-token')
  );
  // Only the button confirms the email.
  await page.reload();
  await page.getByRole('button', { name: 'Confirm my email' }).click();
  await expect(page.getByText('Your email is confirmed.')).toBeVisible();
  await signIn(page, owner);
  await page.waitForURL('/teams/first-team/settings');

  // After the sign-in, a person sees the page of the link, and never another site.
  await signOut(page, owner);
  await page.goto('/teams/first-team/members?from=mail');
  await page.waitForURL(/\/auth\/login\?/);
  await signIn(page, owner);
  await page.waitForURL('/teams/first-team/members?from=mail');
  await signOut(page, owner);
  await page.goto('/auth/login?callbackUrl=//evil.example/x');
  await signIn(page, owner);
  await page.waitForURL('/teams/first-team/settings');

  await page.goto('/teams?newTeam=true');
  await page.getByPlaceholder('Team Name').fill('Other Team');
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Create Team' })
    .click();
  await expect(page.getByText('Team created successfully.')).toBeVisible();

  await page.goto('/teams/other-team/members');
  await page.getByRole('button', { name: 'Invite Member' }).click();
  await page.locator('input[name="email"]').fill(guest.email);
  await page.locator('select[name="role"]').first().selectOption('BILLING');
  await page.getByRole('button', { name: 'Invite', exact: true }).click();
  await expect(page.getByText('Invitation sent!')).toBeVisible();

  const guestPage = await (await browser.newContext()).newPage();
  await guestPage.goto(
    await linkFromMail(guest.email, /Other Team/, '/invitations/')
  );
  await guestPage.getByRole('link', { name: 'Create a new account' }).click();
  await guestPage.getByPlaceholder('Your Name').fill(guest.name);
  await guestPage.getByPlaceholder('Password').fill(guest.password);
  await guestPage.getByRole('button', { name: 'Create Account' }).click();
  await guestPage.waitForURL(/\/auth\/login/);
  await signIn(guestPage, guest);
  await guestPage.getByRole('button', { name: 'Join the Team' }).click();
  await guestPage.waitForURL('/teams/other-team/settings');

  await page.reload();
  const row = page.getByRole('row').filter({ hasText: guest.email });
  await expect(row.getByRole('combobox')).toHaveValue('BILLING');

  await signOut(page, owner);
  await signIn(page, owner);
  await page.waitForURL(/\/teams\/(first|other)-team\/settings/);
});

test('reset the password', async ({ page }) => {
  await page.goto('/auth/forgot-password');
  await page.getByPlaceholder('Email').fill(owner.email);
  await page.getByRole('button').first().click();
  await page.goto(
    await linkFromMail(owner.email, /password/i, '/auth/reset-password/')
  );
  owner.password = 'a-new-long-password';
  await page.locator('input[name="password"]').fill(owner.password);
  await page.locator('input[name="confirmPassword"]').fill(owner.password);
  await page.locator('button[type="submit"]').click();
  await page.waitForURL(/\/auth\/login/);
  await signIn(page, owner);
  await page.waitForURL(/\/teams\/.*\/settings/);
});

test.describe('the core proxy in Next.js', () => {
  // http.request sends the path without changes.
  const get = (path: string, headers: object = {}) =>
    new Promise<{ status?: number; body: string }>((resolve, reject) => {
      const { hostname, port } = new URL(process.env.APP_URL as string);
      http
        .get({ hostname, port, path, headers: { ...headers } }, (response) => {
          let body = '';
          response.on('data', (chunk) => (body += chunk));
          response.on('end', () =>
            resolve({ status: response.statusCode, body })
          );
        })
        .on('error', reject);
    });

  test('answers with JSON when there is no session', async () => {
    const reply = await get('/api/core/v1/views');
    expect(reply.status).toBe(401);
    expect(JSON.parse(reply.body).error.code).toBe('unauthorized');
  });

  for (const path of [
    '/api/core/v1/../admin',
    '/api/core/v1/%2e%2e/admin',
    '/api/core/v1//views',
    '/api/core//evil.example/v1',
    '/api/core/v1/a%2Fb',
    '/api/core/v1/a%5Cb',
  ]) {
    test(`refuses the path ${path}`, async () => {
      const reply = await get(path);
      expect(reply.status).toBe(400);
      expect(JSON.parse(reply.body).error.code).toBe('bad_path');
    });
  }

  test('gives 502 when the core service is down', async ({ page }) => {
    await page.goto('/auth/login');
    await signIn(page, owner);
    await page.waitForURL(/\/teams\/.*\/settings/);
    const reply = await page.evaluate(async () => {
      const response = await fetch('/api/core/v1/views');
      return { status: response.status, body: await response.json() };
    });
    expect(reply.status).toBe(502);
    expect(reply.body.error.code).toBe('core_unavailable');
  });

  test('keeps a query value with the name "path"', async ({ page }) => {
    const core = http.createServer((req, res) =>
      res
        .setHeader('content-type', 'application/json')
        .end(JSON.stringify(req.url))
    );
    await new Promise<void>((resolve) =>
      core.listen(Number(process.env.E2E_CORE_PORT), '127.0.0.1', resolve)
    );
    try {
      await page.goto('/auth/login');
      await signIn(page, owner);
      await page.waitForURL(/\/teams\/.*\/settings/);
      const url = await page.evaluate(async () =>
        (await fetch('/api/core/v1/views?path=x&a=%2F')).json()
      );
      expect(url).toBe('/v1/views?path=x&a=%2F');
    } finally {
      core.closeAllConnections();
      core.close();
    }
  });
});
