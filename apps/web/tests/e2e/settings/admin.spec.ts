/* The staff pages with the real core service. */
import type { ChildProcess } from 'node:child_process';
import { createPublicKey, randomBytes } from 'node:crypto';
import {
  type Locator,
  type Page,
  expect,
  test as base,
} from '@playwright/test';
import type { StaffRole } from '@prisma/client';
import { prisma } from '@/lib/prisma';
import { hashToken } from '@/lib/session-adapter';
import { startCore, stopCore } from '../../support/real-core';
import { checkPage, seriousIssues, watchPolicy } from '../support/page-checks';

const core = '/api/core/v1/admin';
const origin = process.env.APP_URL as string;
const names: Record<StaffRole, string> = {
  superadmin: 'Sara Super',
  operations: 'Omar Operations',
  finance: 'Fay Finance',
  compliance: 'Cora Compliance',
  support: 'Sven Support',
};
const ids = {} as Record<StaffRole, string>;
let service: ChildProcess;

// The rows of one table, without the header.
const rowsOf = (page: Page, table: string) =>
  page.getByRole('table', { name: table }).locator('tbody tr');

const signIn = async (page: Page, role: StaffRole) => {
  const token = randomBytes(32).toString('hex');
  const later = new Date(Date.now() + 60 * 60 * 1000);
  await prisma.session.create({
    data: {
      userId: ids[role],
      sessionToken: hashToken(token),
      expires: later,
      staffSession: { create: { expiresAt: later } },
    },
  });
  await page
    .context()
    .addCookies([
      { name: 'next-auth.session-token', value: token, url: origin },
    ]);
};

const test = base.extend<{ blocked: string[] }>({
  // Each test fails if the policy of the page blocks something.
  blocked: [
    async ({ page }, use) => {
      const blocked = watchPolicy(page);
      await use(blocked);
      expect(blocked).toEqual([]);
    },
    { auto: true },
  ],
});

test.beforeAll(async () => {
  test.setTimeout(120_000);
  for (const role of Object.keys(names) as StaffRole[]) {
    const user = await prisma.user.create({
      data: {
        name: names[role],
        email: `${role}-${Date.now()}@staff.example`,
        emailVerified: new Date(),
        staffMember: { create: { role, totpConfirmedAt: new Date() } },
      },
    });
    ids[role] = user.id;
  }
  const publicKey = createPublicKey(process.env.E2E_TOKEN_KEY as string).export(
    { type: 'spki', format: 'pem' }
  ) as string;
  service = await startCore(
    Number(process.env.E2E_CORE_PORT),
    publicKey.trim().replace(/\n/g, '\\n'),
    { full: true }
  );
});

test.afterAll(() => stopCore(service));

test('the overview shows the present state', async ({ page }) => {
  await signIn(page, 'superadmin');
  await page.goto('/admin');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Overview' })
  ).toBeVisible();
  await expect(page).toHaveTitle('Overview | ProofLead');
  await expect(page.getByText('200 active fields')).toBeVisible();
  await checkPage(page, 'overview');
  const nav = page.getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link')).toHaveText([
    'Overview',
    'Fields',
    'Rates',
    'Brand',
    'Audit',
    'Security',
  ]);
  await nav.getByRole('link', { name: 'Security' }).click();
  await expect(page.getByText('The second factor is active')).toBeVisible();
  await expect(nav.getByRole('link')).toHaveCount(6);
  await checkPage(page, 'security');
});

test('a support user has no other page and no rights', async ({ page }) => {
  await signIn(page, 'support');
  await page.goto('/admin');
  const nav = page.getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link')).toHaveText(['Overview', 'Security']);
  await checkPage(page, 'overview-support');
  for (const name of ['fields', 'rates', 'brand', 'audit']) {
    expect((await page.request.get(`/admin/${name}`)).status()).toBe(404);
    const reply = await page.request.get(`${core}/${name}`);
    expect(reply.status()).toBe(403);
    expect((await reply.json()).error.code).toBe('forbidden');
  }
  const change = await page.request.post(`${core}/fields`, {
    headers: { origin },
    data: { key: 'x1', label: 'X', entity: 'person', type: 'text' },
  });
  expect(change.status()).toBe(403);
});

test.describe('fields', () => {
  const table = 'Company fields';
  const open = async (page: Page) => {
    await signIn(page, 'operations');
    await page.goto('/admin/fields');
    await page.getByRole('tab', { name: 'Company' }).click();
    await expect(rowsOf(page, table).nth(20)).toBeVisible();
  };
  const handles = (page: Page) =>
    page.getByRole('table', { name: table }).getByRole('button', {
      name: /^Move /,
    });
  const orderOf = async (page: Page) =>
    (
      await handles(page).evaluateAll((nodes) =>
        nodes.map((node) => node.getAttribute('aria-label'))
      )
    ).map((name) => name?.replace('Move ', ''));
  const action = async (page: Page, field: string, name: string) => {
    await page
      .getByRole('button', { name: `Actions for ${field}`, exact: true })
      .click();
    await page.getByRole('menuitem', { name, exact: true }).click();
  };
  const saved = (page: Page) =>
    page.waitForResponse(
      (reply) => reply.url().endsWith('/reorder') && reply.ok()
    );

  test('staff add, edit, archive and restore a field', async ({ page }) => {
    test.setTimeout(90_000);
    await open(page);
    await checkPage(page, 'fields');

    await page.getByRole('button', { name: 'Add a field' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add a field' });
    await dialog.getByLabel('Key').fill('Funding Round');
    await dialog.getByLabel('Label').fill('Funding round');
    await dialog.getByLabel('Group').fill('Money');
    await expect(dialog.getByLabel('Applies to')).toHaveValue('company');
    expect(await seriousIssues(page)).toEqual([]);
    await dialog.getByRole('button', { name: 'Add the field' }).click();
    // The core service names the field with the fault.
    await expect(dialog.getByLabel('Key')).toHaveAttribute(
      'aria-invalid',
      'true'
    );
    await dialog.getByLabel('Key').fill('funding_round');
    await dialog.getByLabel('Other names').fill('Round\nLast round');
    await dialog.getByRole('button', { name: 'Add the field' }).click();
    await expect(dialog).toBeHidden();
    // A standard field has the key funding_rounds.
    const isField = { has: page.getByText('funding_round', { exact: true }) };
    const row = rowsOf(page, table).filter(isField);
    await expect(row).toContainText('Funding round');

    await action(page, 'Funding round', 'Edit');
    const edit = page.getByRole('dialog', { name: 'Edit Funding round' });
    await expect(edit.getByLabel('Other names')).toHaveValue(
      'Round\nLast round'
    );
    await edit.getByLabel('Label').fill('Last funding round');
    await edit.getByRole('button', { name: 'Save' }).click();
    await expect(row).toContainText('Last funding round');
    await expect(
      page.getByRole('button', { name: 'Actions for Last funding round' })
    ).toBeFocused();

    await action(page, 'Last funding round', 'Archive');
    const question = page.getByRole('alertdialog');
    await question.getByRole('button', { name: 'Archive' }).click();
    await expect(question.getByLabel('Reason')).toHaveAttribute(
      'aria-invalid',
      'true'
    );
    await question.getByLabel('Reason').fill('Nobody uses it');
    await question.getByRole('button', { name: 'Archive' }).click();
    await expect(question).toBeHidden();
    await expect(row).toHaveCount(0);
    await expect(page.getByRole('main')).toBeFocused();

    await page.getByRole('tab', { name: 'Archived' }).click();
    const old = rowsOf(page, 'Archived fields').filter(isField);
    await expect(old).toContainText('UTC');
    await checkPage(page, 'fields-archived');
    await old.getByRole('button', { name: /^Restore/ }).click();
    await expect(old).toHaveCount(0);
    await expect(page.getByRole('tab', { name: 'Archived' })).toBeFocused();
    await page.getByRole('tab', { name: 'Company' }).click();
    await expect(row).toBeVisible();
  });

  test('the mouse and the keyboard move a field', async ({ page }) => {
    await open(page);
    const before = await orderOf(page);
    const [first, second, third, fourth] = before;
    const handle = (name?: string) =>
      page.getByRole('button', { name: `Move ${name}`, exact: true });

    const middle = async (target: Locator) => {
      const box = (await target.boundingBox())!;
      return [box.x + box.width / 2, box.y + box.height / 2] as const;
    };
    await page.mouse.move(...(await middle(handle(first))));
    await page.mouse.down();
    await page.mouse.move(...(await middle(handle(third))), { steps: 8 });
    const reply = saved(page);
    await page.mouse.up();
    await reply;
    const status = page.getByTestId('move-status');
    await expect(status).toHaveText(
      `${first} is now at position 3 of ${before.length}.`
    );
    await page.reload();
    await page.getByRole('tab', { name: 'Company' }).click();
    await expect(handle(first)).toBeVisible();
    expect((await orderOf(page)).slice(0, 4)).toEqual([
      second,
      third,
      first,
      fourth,
    ]);

    await handle(first).focus();
    await page.keyboard.press('Space');
    await expect(status).toContainText(`${first} is picked up`);
    await page.keyboard.press('ArrowUp');
    await expect(status).toHaveText(
      `${first}, position 2 of ${before.length}.`
    );
    await page.keyboard.press('ArrowUp');
    await expect(handle(first)).toBeFocused();
    const again = saved(page);
    await page.keyboard.press('Space');
    await again;
    await expect(status).toHaveText(
      `${first} is now at position 1 of ${before.length}.`
    );
    await expect(handle(first)).toBeFocused();
    expect(await orderOf(page)).toEqual(before);

    // Escape puts the field back and saves nothing.
    await page.keyboard.press('Space');
    await page.keyboard.press('ArrowDown');
    expect((await orderOf(page))[1]).toBe(first);
    await page.keyboard.press('Escape');
    await expect(status).toContainText('did not move');
    expect(await orderOf(page)).toEqual(before);

    // The menu is for a person who cannot drag.
    const third_ = saved(page);
    await action(page, first as string, 'Move down');
    await third_;
    expect((await orderOf(page)).slice(0, 2)).toEqual([second, first]);
  });

  test('a conflict keeps the typed text', async ({ page }) => {
    await open(page);
    const [name] = await orderOf(page);
    await action(page, name as string, 'Edit');
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Label').fill('My new label');

    const list = await page.request.get(`${core}/fields?entity=company`);
    const [field] = await list.json();
    expect(field.label).toBe(name);
    const other = await page.request.patch(`${core}/fields/${field.id}`, {
      headers: { origin },
      data: { version: field.version, label: 'Label of a colleague' },
    });
    expect(other.status()).toBe(200);

    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog.getByRole('alert')).toContainText(
      'Someone changed this field. Reload to see the new version.'
    );
    await expect(dialog.getByLabel('Label')).toHaveValue('My new label');
    await dialog.getByRole('button', { name: 'Reload' }).click();
    await expect(dialog.getByLabel('Label')).toHaveValue(
      'Label of a colleague'
    );
    await expect(dialog.getByLabel('Label')).toBeFocused();
    await dialog.getByLabel('Label').fill(name as string);
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    expect((await orderOf(page))[0]).toBe(name);

    // The same for the archive: the reason stays.
    await action(page, name as string, 'Archive');
    const question = page.getByRole('alertdialog');
    await question.getByLabel('Reason').fill('Nobody uses it');
    const [now] = await (
      await page.request.get(`${core}/fields?entity=company`)
    ).json();
    const again = await page.request.patch(`${core}/fields/${field.id}`, {
      headers: { origin },
      data: { version: now.version, sortable: !now.sortable },
    });
    expect(again.status()).toBe(200);
    await question.getByRole('button', { name: 'Archive' }).click();
    await expect(question.getByRole('alert')).toContainText(
      'Someone changed this field.'
    );
    await expect(question.getByLabel('Reason')).toHaveValue('Nobody uses it');
    await question.getByRole('button', { name: 'Cancel' }).click();
    await expect(question).toBeHidden();
  });

  test('the end of the second factor opens the security page', async ({
    page,
  }) => {
    await open(page);
    await prisma.staffSession.deleteMany({
      where: { session: { userId: ids.operations } },
    });
    await page.getByRole('tab', { name: 'Archived' }).click();
    await page.waitForURL('/admin/security');
  });
});

test('staff change the rates', async ({ page }) => {
  test.setTimeout(90_000);
  await signIn(page, 'finance');
  await page.goto('/admin/rates');
  const mobile = page.getByLabel('Mobile phone', { exact: true });
  await expect(mobile).toHaveValue('5');
  const example = rowsOf(page, 'Example cost').filter({
    hasText: '1,000 records with a mobile phone',
  });
  await expect(example.getByRole('cell')).toHaveText([
    '1,000 records with a mobile phone',
    '6,000',
    '6,000',
  ]);
  const review = page.getByRole('button', { name: 'Review the change' });
  await mobile.fill('5.5');
  await review.click();
  await expect(mobile).toHaveAttribute('aria-invalid', 'true');
  await expect(mobile).toBeFocused();
  await mobile.fill('6');
  await expect(example.getByRole('cell').last()).toHaveText('7,000');
  await checkPage(page, 'rates');

  await review.click();
  const question = page.getByRole('alertdialog');
  await expect(question).toContainText('Mobile phone: 5 → 6');
  await expect(question).toContainText('6,000 credits now, 7,000 credits');
  await question.getByLabel('Reason').fill('The provider is more expensive');
  expect(await seriousIssues(page)).toEqual([]);
  await question.getByRole('button', { name: 'Save the rates' }).click();
  await expect(question).toBeHidden();
  const history = rowsOf(page, 'History');
  await expect(history).toHaveCount(2);
  await expect(history.first()).toContainText('Active');
  await expect(history.first()).toContainText('Mobile phone: 5 → 6');
  await expect(history.first()).toContainText(names.finance);
  await expect(history.first()).toContainText('The provider is more expensive');
  await expect(history.nth(1)).toContainText('Ended');
  await expect(review).toBeFocused();

  await mobile.fill('7');
  await page.getByLabel('Start', { exact: true }).selectOption('later');
  const time = page.getByLabel('Start time (UTC)');
  await time.fill('2020-01-02T03:04');
  await review.click();
  await question.getByLabel('Reason').fill('A new year');
  await question.getByRole('button', { name: 'Save the rates' }).click();
  await expect(question.getByRole('alert')).toHaveText(
    'The start time is in the past.'
  );
  await question.getByRole('button', { name: 'Cancel' }).click();
  await time.fill('2090-01-02T03:04');
  await page.getByRole('button', { name: 'Add an exception' }).click();
  await page.getByLabel('Plan', { exact: true }).fill('pro');
  await page.getByLabel('Rate', { exact: true }).selectOption('email_record');
  await page.getByLabel('Amount', { exact: true }).fill('2');
  await review.click();
  await expect(question).toContainText('Starts on 2 Jan 2090, 03:04 UTC');
  await question.getByLabel('Reason').fill('A new year');
  await question.getByRole('button', { name: 'Save the rates' }).click();
  await expect(history.first()).toContainText(
    'Starts on 2 Jan 2090, 03:04 UTC'
  );
  await expect(history.first()).toContainText(
    'pro, Email record: no exception → 2'
  );
  // The form shows the active rates again, and not the later ones.
  await expect(mobile).toHaveValue('6');
  await checkPage(page, 'rates-later');

  // A version has all rates, so the later one also replaces a change of now.
  const bounce = page.getByLabel('Time to report a bounce');
  await bounce.fill('15');
  await review.click();
  await expect(question).toContainText(
    'Other rates start on 2 Jan 2090, 03:04 UTC.'
  );
  await question.getByRole('button', { name: 'Cancel' }).click();
  // After the later version, the old amounts of this form are changes too.
  await page.getByLabel('Start', { exact: true }).selectOption('later');
  await time.fill('2091-01-01T00:00');
  await review.click();
  await expect(question).toContainText(
    'Compared with the rates from 2 Jan 2090, 03:04 UTC'
  );
  await expect(question).toContainText('Mobile phone: 7 → 6');
  await question.getByRole('button', { name: 'Cancel' }).click();

  await history.first().getByRole('button', { name: 'Delete' }).click();
  await question.getByRole('button', { name: 'Delete' }).click();
  await expect(history).toHaveCount(2);
  await expect(page.getByRole('main')).toBeFocused();
});

test('a change of the rates by a colleague does not get lost', async ({
  page,
}) => {
  await signIn(page, 'finance');
  await page.goto('/admin/rates');
  const bounce = page.getByLabel('Time to report a bounce');
  await bounce.fill('20');
  const [{ card }] = await (await page.request.get(`${core}/rates`)).json();
  const other = await page.request.post(`${core}/rates`, {
    headers: { origin },
    data: { card: { ...card, grace_days: 4 }, reason: 'A longer grace' },
  });
  expect(other.status()).toBe(201);
  await page.getByRole('button', { name: 'Review the change' }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'Someone changed the rates. Reload to see the new version.'
  );
  await expect(bounce).toHaveValue('20');
  await page.getByRole('button', { name: 'Reload' }).click();
  await expect(bounce).toHaveValue('14');
  await expect(page.getByLabel('Grace after a failed payment')).toHaveValue(
    '4'
  );
});

test('staff change the brand, and restore the old one', async ({
  page,
  browser,
}) => {
  test.setTimeout(120_000);
  await signIn(page, 'superadmin');
  await page.goto('/admin/brand');
  const name = page.getByLabel('Product name');
  await expect(name).toHaveValue('ProofLead');
  const preview = page.getByRole('region', { name: 'Preview' });
  await expect(preview.getByText('ProofLead').first()).toBeVisible();
  const accent = page.getByLabel('Accent colour', { exact: true });
  const ink = page.getByLabel('Text on the accent', { exact: true });

  await accent.fill('#201a17');
  await ink.fill('#ffffff');
  await expect(page.getByText('This accent is very dark.')).toBeVisible();
  await ink.fill('#333333');
  await page.getByRole('button', { name: 'Save the draft' }).click();
  await expect(accent).toHaveAttribute('aria-invalid', 'true');
  await expect(name).toHaveValue('ProofLead');

  await name.fill('Northline');
  await accent.fill('#86dcd3');
  await ink.fill('#05302c');
  await expect(page.getByText('This accent is very dark.')).toBeHidden();
  await page.getByLabel('Logo for dark areas').setInputFiles({
    name: 'logo.svg',
    mimeType: 'image/svg+xml',
    buffer: Buffer.from(
      '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="28">' +
        '<rect width="140" height="28" rx="6" fill="#86dcd3"/></svg>'
    ),
  });
  const logo = preview.getByRole('img', { name: 'Northline' }).first();
  await expect(logo).toBeVisible();
  await expect
    .poll(() => logo.evaluate((node: HTMLImageElement) => node.naturalWidth))
    .toBe(140);
  await expect(preview.getByText('Main action')).toHaveCSS(
    'background-color',
    'rgb(134, 220, 211)'
  );
  await page.getByRole('button', { name: 'Save the draft' }).click();
  await expect(page.getByText('The draft is saved.')).toBeVisible();
  await page.reload();
  await expect(name).toHaveValue('Northline');
  await expect(logo).toBeVisible();
  await checkPage(page, 'brand');

  // A colleague changes the draft.
  await name.fill('Northline Data');
  const draft = (await (await page.request.get(`${core}/brand`)).json()).draft;
  const { id, status, published_at, ...values } = draft;
  expect([Boolean(id), status, published_at]).toEqual([true, 'draft', null]);
  const other = await page.request.put(`${core}/brand/draft`, {
    headers: { origin },
    data: { ...values, sender_name: 'Colleague' },
  });
  expect(other.status()).toBe(200);
  await page.getByRole('button', { name: 'Save the draft' }).click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'Someone changed this brand. Reload to see the new version.'
  );
  await expect(name).toHaveValue('Northline Data');
  await page.getByRole('button', { name: 'Reload' }).click();
  await expect(name).toHaveValue('Northline');
  const sender = page.getByLabel('Sender name');
  await expect(sender).toHaveValue('Colleague');

  // A person types while the save runs.
  await page.route('**/brand/draft', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 700));
    await route.continue();
  });
  await sender.fill('Northline Team');
  const answer = page.waitForResponse('**/brand/draft');
  await page.getByRole('button', { name: 'Save the draft' }).click();
  await name.fill('Northline Later');
  await answer;
  await expect(
    page.getByText('You have changes that are not saved.')
  ).toBeVisible();
  await expect(name).toHaveValue('Northline Later');
  await page.unroute('**/brand/draft');
  await name.fill('Northline');
  await expect(
    page.getByText('Customers do not see this draft yet.')
  ).toBeVisible();

  // A colleague changes the draft before the publication.
  const latest = (await (await page.request.get(`${core}/brand`)).json()).draft;
  expect(latest.sender_name).toBe('Northline Team');
  const third = await page.request.put(`${core}/brand/draft`, {
    headers: { origin },
    data: { ...values, version: latest.version, sender_name: 'Colleague two' },
  });
  expect(third.status()).toBe(200);
  await page.getByRole('button', { name: 'Publish' }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Publish' })
    .click();
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'Someone changed this brand. Reload to see the new version.'
  );
  await page.getByRole('button', { name: 'Reload' }).click();
  await expect(sender).toHaveValue('Colleague two');

  await page.getByRole('button', { name: 'Publish' }).click();
  const question = page.getByRole('alertdialog');
  await question.getByRole('button', { name: 'Publish' }).click();
  await expect(question).toBeHidden();

  // A visitor. The web app keeps a brand for some seconds.
  const visitor = await browser.newPage();
  const titleIs = (title: string) =>
    expect(async () => {
      await visitor.goto(`${origin}/auth/login`);
      await expect(visitor).toHaveTitle(title, { timeout: 500 });
    }).toPass({ timeout: 30_000 });
  await titleIs('Sign in | Northline');
  await expect(visitor.getByRole('img', { name: 'Northline' })).toBeVisible();
  await expect(visitor.getByRole('button', { name: 'Sign in' })).toHaveCSS(
    'background-color',
    'rgb(134, 220, 211)'
  );

  const old = rowsOf(page, 'Old brands').filter({ hasText: 'ProofLead' });
  await old.getByRole('button', { name: /^Restore/ }).click();
  await question.getByRole('button', { name: 'Restore' }).click();
  await expect(question).toBeHidden();
  await expect(name).toHaveValue('ProofLead');
  await titleIs('Sign in | ProofLead');
  await visitor.close();
});

test.describe('audit', () => {
  const list = 'Product changes';
  test.beforeEach(async ({ page }) => {
    // The other tests can make rows too. This test needs at least one row of two persons.
    await signIn(page, 'superadmin');
    for (const label of ['Audit test one', 'Audit test two']) {
      const reply = await page.request.get(`${core}/fields?entity=person`);
      const [field] = await reply.json();
      const change = await page.request.patch(`${core}/fields/${field.id}`, {
        headers: { origin },
        data: { version: field.version, label },
      });
      expect(change.status()).toBe(200);
    }
    await page.context().clearCookies();
    await signIn(page, 'compliance');
    await page.goto('/admin/audit');
    await expect(rowsOf(page, list).first()).toBeVisible();
  });

  test('staff filter the log and see the values', async ({ page }) => {
    test.setTimeout(90_000);
    await checkPage(page, 'audit');
    await page.getByLabel('Person').selectOption(ids.superadmin);
    await page.getByLabel('Action').selectOption('field.update');
    const rows = rowsOf(page, list);
    await expect(rows.first()).toContainText(names.superadmin);
    await expect(rows.first()).toContainText('field.update');
    await expect(rows.filter({ hasNotText: 'field.update' })).toHaveCount(0);
    await rows
      .first()
      .getByRole('button', { name: /^Details/ })
      .click();
    const dialog = page.getByRole('dialog');
    const label = dialog.getByRole('row').filter({ hasText: 'label' });
    await expect(label).toContainText('Audit test one');
    await expect(label).toContainText('Audit test two');
    expect(await seriousIssues(page)).toEqual([]);
    await page.keyboard.press('Escape');

    await page.getByLabel('To', { exact: true }).fill('2020-01-01');
    await expect(page.getByText('No rows for this filter')).toBeVisible();
    await page.getByRole('button', { name: 'Clear the filter' }).click();
    await expect(rows.first()).toBeVisible();
    await expect(page.getByLabel('Person')).toHaveValue('');
    const today = new Date().toISOString().slice(0, 10);
    await page.getByLabel('From', { exact: true }).fill(today);
    await page.getByLabel('To', { exact: true }).fill(today);
    await expect(rows.first()).toBeVisible();
  });

  test('staff read the events of staff access', async ({ page }) => {
    await prisma.staffEvent.createMany({
      data: Array.from({ length: 51 }, (_, i) => ({
        actor: i ? 'command:Terminal Tom' : ids.superadmin,
        action: 'granted',
        target: ids.support,
        after: { role: 'support', disabled: false },
      })),
    });
    await page.getByRole('tab', { name: 'Staff access' }).click();
    const rows = rowsOf(page, 'Staff access');
    await expect(rows).toHaveCount(50);
    await expect(rows.first()).toContainText('Terminal Tom');
    await expect(rows.first()).toContainText(names.support);
    await checkPage(page, 'audit-staff');
    const older = page.getByRole('button', { name: 'Older' });
    await older.click();
    await expect(page.getByText('Page 2')).toBeVisible();
    await expect(rows.first()).toContainText(names.superadmin);
    await page.getByRole('button', { name: 'Newer' }).click();
    await expect(page.getByText('Page 1')).toBeVisible();
    await expect(rows).toHaveCount(50);
  });

  test('staff check the chain', async ({ page }) => {
    const button = page.getByRole('button', { name: 'Check the log' });
    const result = page.getByTestId('chain-result');
    await expect(result).toHaveText('Not checked on this page yet.');
    await button.click();
    await expect(result).toContainText('The log is complete.');
    await expect(result).toContainText('cannot find rows that are missing at');
    await expect(button).toBeFocused();

    // A long log, a different check, and then a log that became shorter.
    const asked: string[] = [];
    let answers: [number, object][] = [];
    await page.route(/\/admin\/audit\/chain/, async (route) => {
      asked.push(new URL(route.request().url()).searchParams.get('after')!);
      const [status, json] = answers.shift() ?? [
        200,
        { ok: true, first_bad_id: null, checked: 10_000, next_after: 10_000 },
      ];
      await new Promise((resolve) => setTimeout(resolve, 100));
      await route.fulfill({ status, json });
    });
    const refuse = (code: string): [number, object] => [
      409,
      { error: { code, message: 'No', fields: {} } },
    ];
    answers = [
      [
        200,
        { ok: true, first_bad_id: null, checked: 10_000, next_after: 10_000 },
      ],
      refuse('check_running'),
      refuse('log_changed'),
    ];
    await button.click();
    await expect(result).toContainText('10,000 rows checked');
    await expect(result).toContainText('The check failed. The log is shorter');
    expect(asked).toEqual(['0', '10000', '10000']);

    answers = [[200, { ok: false, first_bad_id: 7, checked: 7 }]];
    await button.click();
    await expect(result).toContainText('The check failed at row 7.');

    // Without an end, only the person can stop it.
    await button.click();
    await expect(result).toContainText('rows checked');
    await page.getByRole('button', { name: 'Stop' }).click();
    await expect(result).toContainText('You stopped the check');
    await expect(result).not.toContainText('complete');
    await expect(button).toBeFocused();
  });
});
