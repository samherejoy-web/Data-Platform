import { spawnSync } from 'node:child_process';
import AxeBuilder from '@axe-core/playwright';
import { type Page, expect, test } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { codeAt, stepOf } from '@/lib/staff/totp';
import { JoinPage, LoginPage } from '../support/fixtures';
import { user } from '../support/helper';

// The later tests use the second factor of the first test.
test.describe.configure({ mode: 'serial' });

const staff = {
  name: 'Sam Staff',
  email: `staff-${Date.now()}@company.example`,
  password: 'a-long-password',
};
let secret: Buffer;
let recoveryCodes: string[];

const signIn = async (
  page: Page,
  person: { email: string; password: string }
) => {
  const login = new LoginPage(page);
  await login.goto();
  await login.credentialLogin(person.email, person.password);
  await page.waitForURL(/\/teams\/.*\/settings/);
};

const fromBase32 = (text: string) => {
  const bits = Array.from(text, (letter) =>
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
      .indexOf(letter)
      .toString(2)
      .padStart(5, '0')
  ).join('');
  return Buffer.from(
    (bits.match(/.{8}/g) ?? []).map((byte) => parseInt(byte, 2))
  );
};

const enter = async (page: Page, code: string, button: string) => {
  await page.getByRole('textbox', { name: 'Code' }).fill(code);
  await page.getByRole('button', { name: button }).click();
};

const problems = async (page: Page) => {
  const { violations } = await new AxeBuilder({ page }).analyze();
  return violations
    .filter(({ impact }) => impact === 'serious' || impact === 'critical')
    .map(({ id }) => id);
};

test('staff set up the second factor', async ({ page }) => {
  const join = new JoinPage(page, staff, 'Staff Team');
  await join.goto();
  await join.signUp();
  const grant = spawnSync(
    'npm',
    ['run', '--silent', 'staff:grant', '--', staff.email, 'superadmin'],
    { encoding: 'utf8' }
  );
  expect(grant.stderr).toBe('');
  expect(grant.status).toBe(0);

  await signIn(page, staff);
  await page.goto('/admin/security');
  await page.getByRole('button', { name: 'Start the setup' }).click();
  await expect(page.getByRole('img', { name: /QR code/ })).toBeVisible();
  // The policy of the page lets the picture load.
  expect(
    await page
      .getByRole('img', { name: /QR code/ })
      .evaluate((image: HTMLImageElement) => image.naturalWidth)
  ).toBeGreaterThan(100);
  expect(await problems(page)).toEqual([]);
  secret = fromBase32(
    ((await page.getByTestId('totp-secret').textContent()) ?? '').replace(
      /\s/g,
      ''
    )
  );
  expect(secret).toHaveLength(20);

  await enter(page, '12', 'Confirm');
  await expect(page.getByText('This code does not work.')).toBeVisible();
  await enter(page, codeAt(secret, stepOf(new Date())), 'Confirm');
  await expect(
    page.getByRole('heading', { name: 'Save your recovery codes' })
  ).toBeVisible();
  expect(await problems(page)).toEqual([]);
  recoveryCodes = await page.getByRole('listitem').allTextContents();
  recoveryCodes = recoveryCodes.filter((text) => /^[a-z2-7-]{19}$/.test(text));
  expect(recoveryCodes).toHaveLength(10);
  await page.getByRole('button', { name: 'I saved the codes' }).click();
  await expect(page.getByText('The second factor is active')).toBeVisible();
  await page.reload();
  await expect(page.getByText('The second factor is active')).toBeVisible();
});

test('a new sign-in needs a new code', async ({ page }) => {
  await signIn(page, staff);
  await page.goto('/admin/security');
  const old = (await page.context().cookies()).find(({ name }) =>
    name.endsWith('session-token')
  );
  // The setup used the code of its time step.
  const { lastStep } = await prisma.staffMember.findFirstOrThrow({
    where: { user: { email: staff.email } },
  });
  await enter(page, codeAt(secret, lastStep as number), 'Continue');
  await expect(page.getByText('This code does not work.')).toBeVisible();
  const next = Math.max((lastStep as number) + 1, stepOf(new Date()));
  await enter(page, codeAt(secret, next), 'Continue');
  await expect(page.getByText('The second factor is active')).toBeVisible();
  const now = (await page.context().cookies()).find(({ name }) =>
    name.endsWith('session-token')
  );
  expect(now?.value).not.toBe(old?.value);
  // The login session is still open on the other pages.
  await page.goto('/teams');
  await expect(page).toHaveURL(/\/teams/);
});

test('a recovery code opens the second factor', async ({ page }) => {
  await signIn(page, staff);
  await page.goto('/admin/security');
  await enter(page, recoveryCodes[0], 'Continue');
  await expect(page.getByText('The second factor is active')).toBeVisible();
});

test('another person sees the page of an address that does not exist', async ({
  page,
}) => {
  await signIn(page, user);
  const read = async (path: string) => {
    const reply = await page.request.get(path);
    const headers = reply.headers();
    delete headers.date;
    return { status: reply.status(), headers, body: await reply.text() };
  };
  const missing = await read('/nothing/here');
  expect(missing.status).toBe(404);
  for (const path of ['/admin/security', '/admin/nothing'])
    expect(await read(path)).toEqual(missing);

  const route = await read('/api/staff/nothing');
  expect(route.status).toBe(404);
  for (const path of ['/api/staff', '/api/staff/me', '/api/staff/members'])
    expect(await read(path)).toEqual(route);
});
