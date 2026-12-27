/* Each customer page: accessible, usable on a phone, and without forbidden words. */
import { type Page, expect, test } from '@playwright/test';
import { Role } from '@prisma/client';
import { hashPassword } from '@/lib/auth';
import { prisma } from '@/lib/prisma';
import { mailsTo } from './support/mail';
import {
  FORBIDDEN,
  checkPage,
  seriousIssues,
  textsOf,
  watchPolicy,
} from './support/page-checks';

const stamp = Date.now();
const password = 'a-long-password';
const slug = `pages-${stamp}`;
const mail = (name: string) => `${name}-${stamp}@pages.example`;
const people = {
  owner: { name: 'Paula Owner', email: mail('owner'), role: Role.OWNER },
  admin: { name: 'Adam Admin', email: mail('admin'), role: Role.ADMIN },
  member: { name: 'Mia Member', email: mail('member'), role: Role.MEMBER },
  billing: { name: 'Bill Payer', email: mail('billing'), role: Role.BILLING },
};

test.beforeAll(async () => {
  const hash = await hashPassword(password);
  const team = await prisma.team.create({
    data: { name: 'Pages & Company', slug },
  });
  for (const { name, email, role } of Object.values(people))
    await prisma.user.create({
      data: {
        name,
        email,
        password: hash,
        emailVerified: new Date(),
        teamMembers: { create: { teamId: team.id, role } },
      },
    });
});

test.afterAll(async () => {
  await prisma.team.deleteMany({ where: { slug } });
});

const signIn = async (page: Page, { email }: { email: string }) => {
  await page.goto('/auth/login');
  await page.getByPlaceholder('Email').fill(email);
  await page.getByPlaceholder('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(`/teams/${slug}/settings`);
};

const visitorPages: [string, string, string][] = [
  ['sign-in', '/auth/login', 'Welcome back'],
  ['sign-in-error', '/auth/login?error=token-not-found', 'Welcome back'],
  ['sign-up', '/auth/join', 'Get started'],
  ['confirm-email', '/auth/confirm-email', 'Confirm your email'],
  ['confirm-button', '/auth/confirm-email-token?token=x', 'Confirm your email'],
  ['forgot-password', '/auth/forgot-password', 'Reset Password'],
  ['reset-password', '/auth/reset-password/x', 'Reset Password'],
  [
    'resend',
    '/auth/resend-email-token?error=confirm-link-expired',
    'Confirm your email',
  ],
  ['sso', '/auth/sso', 'Sign in with SAML SSO'],
  ['magic-link', '/auth/magic-link', 'Welcome back'],
  ['opt-out', '/opt-out', 'Remove my data'],
  ['opt-out-button', '/opt-out?token=x', 'Remove my data'],
  ['not-found', '/auth/no-such-page', 'Page not found'],
];

for (const [name, path, heading] of visitorPages) {
  test(`the page ${name} is good`, async ({ page }) => {
    const blocked = watchPolicy(page);
    await page.goto(path);
    await expect(
      page.getByRole('heading', { level: 1, name: heading })
    ).toBeVisible();
    await expect(page).toHaveTitle(/ \| ProofLead$/);
    await checkPage(page, name);
    expect(blocked).toEqual([]);
  });
}

test('the pages of a team are good', async ({ page }) => {
  test.setTimeout(180_000);
  const blocked = watchPolicy(page);
  await signIn(page, people.owner);
  const teamPages: [string, string, string][] = [
    ['settings', `/teams/${slug}/settings`, 'Team Settings'],
    ['members', `/teams/${slug}/members`, 'Members'],
    ['api-keys', `/teams/${slug}/api-keys`, 'API Keys'],
    ['team-sso', `/teams/${slug}/sso`, 'Manage SSO Connections'],
    ['team-dsync', `/teams/${slug}/directory-sync`, 'Manage DSync'],
    ['teams', '/teams', 'All Teams'],
    ['account', '/settings/account', 'Account'],
    ['security', '/settings/security', 'Browser Sessions'],
    ['saml-config', '/well-known/saml-configuration', 'Service Provider'],
  ];
  for (const [name, path, heading] of teamPages) {
    await page.goto(path);
    await expect(
      page.getByRole('heading', { name: heading }).first()
    ).toBeVisible();
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);
    await expect(page).toHaveTitle(/ \| ProofLead$/);
    await checkPage(page, name);
  }
  expect(blocked).toEqual([]);
});

test('the forms of the SSO library are good', async ({ page }) => {
  test.setTimeout(120_000);
  const blocked = watchPolicy(page);
  await signIn(page, people.owner);
  await page.goto(`/teams/${slug}/sso`);
  await page.getByRole('button', { name: 'New Connection' }).click();
  await expect(page.getByLabel('Raw IdP XML')).toBeVisible();
  await checkPage(page, 'team-sso-new');
  await page.goto(`/teams/${slug}/directory-sync`);
  await page.getByRole('button', { name: 'New Directory' }).click();
  await page.getByLabel('Directory name').fill('A directory');
  await checkPage(page, 'team-dsync-new');
  await page.getByRole('button', { name: 'Create Directory' }).click();
  await expect(page.getByLabel('SCIM Endpoint')).toBeVisible();
  await checkPage(page, 'team-dsync-edit');
  await page.goto(`/teams/${slug}/directory-sync`);
  await expect(page.getByRole('cell', { name: 'A directory' })).toBeVisible();
  await checkPage(page, 'team-dsync-list');
  await page.getByLabel('Edit').click();
  await page.getByRole('button', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Confirm' }).click();
  await expect(page.getByText('Connection deleted')).toBeVisible();
  expect(blocked).toEqual([]);
});

test('the open layers are good', async ({ page }) => {
  test.setTimeout(120_000);
  const blocked = watchPolicy(page);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await signIn(page, people.owner);

  await page.getByRole('button', { name: people.owner.name }).click();
  await expect(page.getByRole('menuitem', { name: 'Sign out' })).toBeVisible();
  await checkPage(page, 'user-menu');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Pages & Company' }).click();
  await expect(page.getByRole('menuitem', { name: 'New Team' })).toBeVisible();
  await checkPage(page, 'team-menu');

  await page.goto(`/teams/${slug}/members`);
  await page.getByRole('button', { name: 'Invite Member' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await checkPageDialog(page, 'invite');
  // The dialog keeps the focus after the removal of the link and of its button.
  await page.getByRole('button', { name: 'Create Link' }).click();
  await expect(
    page.getByRole('textbox', { name: 'Share your team' })
  ).toBeVisible();
  await page.getByRole('button', { name: 'Delete link' }).click();
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Delete' })
    .click();
  await expect(page.getByText('Invitation link deleted.')).toBeVisible();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  expect(
    await page.evaluate(() =>
      Boolean(document.activeElement?.closest('[role=dialog]'))
    )
  ).toBe(true);

  await page.goto('/teams?newTeam=true');
  await expect(page.getByRole('dialog')).toBeVisible();
  await checkPageDialog(page, 'new-team');
  await page.goto(`/teams/${slug}/settings`);
  await page.getByRole('button', { name: 'Remove Team' }).click();
  await expect(page.getByRole('alertdialog')).toBeVisible();
  await checkPageDialog(page, 'remove-team');
  expect(blocked).toEqual([]);
});

// A picture of the full page does not show a dialog in its place, so these checks are different.
const checkPageDialog = async (page: Page, name: string) => {
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    if (process.env.E2E_SCREENS)
      await page.screenshot({
        path: `${process.env.E2E_SCREENS}/${name}-${width}.png`,
      });
    const box = await page
      .getByRole(name === 'remove-team' ? 'alertdialog' : 'dialog')
      .boundingBox();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(width);
    expect(await seriousIssues(page), name).toEqual([]);
    expect(await textsOf(page), name).not.toMatch(FORBIDDEN);
  }
};

test('a new person without a team sees a useful empty page', async ({
  page,
}) => {
  const email = mail('lonely');
  await prisma.user.create({
    data: {
      name: 'Lonely Person',
      email,
      password: await hashPassword(password),
      emailVerified: new Date(),
    },
  });
  await page.goto('/auth/login');
  await page.getByPlaceholder('Email').fill(email);
  await page.getByPlaceholder('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByText('You have no teams')).toBeVisible();
  await checkPage(page, 'teams-empty');
});

test('the keyboard operates the header and the sign-out', async ({ page }) => {
  await signIn(page, people.owner);
  await page.goto('/settings/account');
  await page.keyboard.press('Tab');
  const skip = page.getByRole('link', { name: 'Skip to content' });
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  const menu = page.getByRole('button', { name: people.owner.name });
  await menu.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menuitem', { name: 'Account' })).toBeFocused();
  await page.keyboard.press('End');
  await expect(page.getByRole('menuitem', { name: 'Sign out' })).toBeFocused();
  await page.keyboard.press('Enter');
  await page.waitForURL(/\/auth\/login/);
});

test.describe('the role lists', () => {
  const rowOf = (page: Page, { email }: { email: string }) =>
    page.getByRole('row').filter({ hasText: email });

  test('an admin sees only the roles that an admin can give', async ({
    page,
  }) => {
    await signIn(page, people.admin);
    await page.goto(`/teams/${slug}/members`);
    const list = rowOf(page, people.member).getByRole('combobox');
    await expect(list.getByRole('option')).toHaveText(['Member', 'Admin']);
    // An admin cannot change an owner.
    const owner = rowOf(page, people.owner);
    await expect(
      owner.getByRole('cell', { name: 'Owner', exact: true })
    ).toBeVisible();
    await expect(owner.getByRole('combobox')).toHaveCount(0);
    await expect(owner.getByRole('button', { name: 'Remove' })).toHaveCount(0);
    // An admin can take the billing role away, but cannot give it back.
    const billing = rowOf(page, people.billing);
    await expect(billing.getByRole('button', { name: 'Remove' })).toBeVisible();
    const billingList = billing.getByRole('combobox');
    await expect(billingList).toHaveValue('BILLING');
    await expect(billingList.getByRole('option')).toHaveText([
      'Billing',
      'Member',
      'Admin',
    ]);
    await expect(
      billingList.getByRole('option', { name: 'Billing' })
    ).toBeDisabled();
    await billingList.selectOption('MEMBER');
    await expect(
      page.getByText('Member role updated successfully.')
    ).toBeVisible();
    await expect(billingList.getByRole('option')).toHaveText([
      'Member',
      'Admin',
    ]);
    await prisma.teamMember.updateMany({
      where: { user: { email: people.billing.email } },
      data: { role: Role.BILLING },
    });
    await page.getByRole('button', { name: 'Invite Member' }).click();
    for (const field of await page.locator('select[name="role"]').all())
      await expect(field.getByRole('option')).toHaveText(['Member', 'Admin']);
  });

  test('the list goes back after a refusal, and keeps an accepted role', async ({
    page,
  }) => {
    await signIn(page, people.owner);
    await page.goto(`/teams/${slug}/members`);
    const list = rowOf(page, people.member).getByRole('combobox');
    await expect(list.getByRole('option')).toHaveCount(4);

    await page.route('**/members', (route) =>
      route.request().method() === 'PATCH'
        ? route.fulfill({
            status: 403,
            json: { error: { code: 'forbidden', message: 'Not permitted.' } },
          })
        : route.continue()
    );
    await list.selectOption('ADMIN');
    await expect(page.getByText('Not permitted.')).toBeVisible();
    await expect(list).toHaveValue('MEMBER');

    await page.unroute('**/members');
    await list.selectOption('ADMIN');
    await expect(
      page.getByText('Member role updated successfully.')
    ).toBeVisible();
    await expect(list).toHaveValue('ADMIN');
    await list.selectOption('MEMBER');
    await expect(list).toHaveValue('MEMBER');
  });
});

test('the pages of an invitation are good', async ({ page }) => {
  test.setTimeout(180_000);
  const blocked = watchPolicy(page);
  const team = await prisma.team.findUniqueOrThrow({ where: { slug } });
  const owner = await prisma.user.findUniqueOrThrow({
    where: { email: people.owner.email },
  });
  const invite = async (name: string, data: object) => {
    const token = `${name}-${stamp}`;
    await prisma.invitation.create({
      data: {
        token,
        teamId: team.id,
        invitedBy: owner.id,
        expires: new Date(Date.now() + 3_600_000),
        ...data,
      },
    });
    return token;
  };
  const byMail = await invite('by-mail', { email: mail('guest') });
  const byLink = await invite('by-link', { sentViaEmail: false });
  const domains = await invite('domains', {
    sentViaEmail: false,
    allowedDomains: ['one.example', 'two.example'],
  });
  const open = async (path: string, text: string | RegExp, name: string) => {
    await page.goto(path);
    await expect(page.getByText(text).first()).toBeVisible();
    await checkPage(page, name);
  };

  const accept = 'You can accept the invitation';
  await open(`/invitations/${byMail}`, 'To continue, you must', 'invitation');
  await open('/invitations/unknown', /not found|expired/i, 'invitation-bad');
  await open(`/auth/join?token=${byMail}`, 'Create Account', 'join-by-mail');
  await expect(page.getByLabel('Email')).toHaveValue(mail('guest'));
  await open(`/auth/join?token=${byLink}`, 'Create Account', 'join-by-link');
  await expect(page.getByLabel('Email')).toBeEnabled();

  await signIn(page, people.member);
  const other = 'does not match the email address';
  await open(`/invitations/${byMail}`, other, 'invitation-other-email');
  await open(`/invitations/${domains}`, 'one.example', 'invitation-domain');
  await open(`/invitations/${byLink}`, accept, 'invitation-accept');
  expect(blocked).toEqual([]);
});

test('the page for a new password asks for the name after two sign-ups', async ({
  page,
}) => {
  const blocked = watchPolicy(page);
  const email = mail('twice');
  const token = `reset-${stamp}`;
  await prisma.user.create({
    data: { name: 'First Name', email, password: null },
  });
  await prisma.passwordReset.create({
    data: { email, token, expiresAt: new Date(Date.now() + 3_600_000) },
  });
  await page.goto(`/auth/reset-password/${token}`);
  await expect(page.getByLabel('Name')).toHaveValue('First Name');
  await checkPage(page, 'reset-password-name');
  expect(blocked).toEqual([]);
});

test('the billing page is good', async ({ page }) => {
  const blocked = watchPolicy(page);
  const id = `billing-${stamp}`;
  // With an id of a customer, the page does not call Stripe.
  await prisma.team.update({ where: { slug }, data: { billingId: id } });
  const price = {
    billingScheme: 'per_unit',
    currency: 'USD',
    type: 'recurring',
    created: new Date(),
  };
  await prisma.service.create({
    data: {
      id,
      name: 'Growth',
      description: 'For a growing team',
      features: ['More searches'],
      image: '',
      created: new Date(),
      Price: {
        create: [
          { ...price, id, amount: 49, metadata: { interval: 'month' } },
          { ...price, amount: 490, metadata: { interval: 'year' } },
        ],
      },
    },
  });
  await prisma.subscription.create({
    data: {
      id,
      customerId: id,
      priceId: id,
      active: true,
      startDate: new Date(),
      endDate: new Date(Date.now() + 86_400_000),
    },
  });
  await page.route('**/api/brand', (route) =>
    route.fulfill({
      json: { data: { support_email: 'help@prooflead.example' } },
    })
  );
  await signIn(page, people.owner);
  await page.goto(`/teams/${slug}/billing`);
  await expect(page.getByRole('cell', { name: 'Growth' })).toBeVisible();
  await expect(page.getByRole('button', { name: '$490 / year' })).toBeVisible();
  await expect(
    page.getByRole('link', { name: 'Contact Support' })
  ).toHaveAttribute('href', 'mailto:help@prooflead.example');
  await checkPage(page, 'billing');
  expect(blocked).toEqual([]);
  await prisma.subscription.delete({ where: { id } });
  await prisma.service.delete({ where: { id } });
});

test('the dialog for a new API key is good', async ({ page }) => {
  test.setTimeout(90_000);
  const blocked = watchPolicy(page);
  await signIn(page, people.owner);
  await page.goto(`/teams/${slug}/api-keys`);
  await page.getByRole('button', { name: 'Create API Key' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await checkPageDialog(page, 'api-key-name');
  await dialog.getByLabel('Name').fill('A key');
  await dialog.getByRole('button', { name: 'Create API Key' }).click();
  await expect(dialog.getByText('Save this API key')).toBeVisible();
  await checkPageDialog(page, 'api-key-new');
  expect(blocked).toEqual([]);
});

test('a bad form moves the focus, and an old error ends', async ({ page }) => {
  await page.goto('/auth/join');
  await page.getByPlaceholder('Your Name').fill('Nora');
  await page.getByRole('button', { name: 'Create Account' }).click();
  await expect(page.getByPlaceholder('Team Name')).toBeFocused();
  // A correction of the value does not move the focus.
  await page.keyboard.type('N');
  await expect(page.getByPlaceholder('Team Name')).toBeFocused();

  // The sign-in page shows its error in the page.
  await page.goto('/auth/login');
  const button = page.getByRole('button', { name: 'Sign in' });
  const error = page.getByRole('main').getByRole('alert');
  const fail = async () => {
    await page.getByPlaceholder('Email').fill(mail('nobody'));
    await page.getByPlaceholder('Password').fill('a-wrong-password');
    await button.click();
    await expect(error).toHaveCount(1);
  };
  await fail();
  // The next submit, with an empty field.
  await button.click();
  await expect(error).toHaveCount(0);
  // The refusal made both fields empty.
  await expect(page.getByPlaceholder('Email')).toBeFocused();

  // Other forms show it in a message above the page.
  const toast = page.getByRole('button', { name: 'Close message' });
  await page.route('**/api/auth/join', (route) =>
    route.fulfill({
      status: 400,
      json: { error: { code: 'bad_request', message: 'Not possible.' } },
    })
  );
  await page.goto('/auth/join');
  await page.getByPlaceholder('Your Name').fill('Nora');
  await page.getByPlaceholder('Team Name').fill('Nora Team');
  await page.getByPlaceholder('name@company.example').fill(mail('nobody'));
  await page.getByPlaceholder('Password').fill(password);
  const create = page.getByRole('button', { name: 'Create Account' });
  await create.click();
  await expect(toast).toHaveCount(1);
  // The next submit, also with an empty field.
  await page.getByPlaceholder('Password').fill('');
  await create.click();
  await expect(toast).toHaveCount(0);
  // The next page.
  await page.getByPlaceholder('Password').fill(password);
  await create.click();
  await expect(toast).toHaveCount(1);
  await page.getByRole('link', { name: 'Sign in' }).click();
  await page.waitForURL('/auth/login');
  await expect(toast).toHaveCount(0);
});

test('the mails have the dark design and no forbidden word', async ({
  page,
}) => {
  test.setTimeout(90_000);
  const newcomer = mail('newcomer');
  for (const email of [newcomer, people.owner.email]) {
    await page.goto('/auth/join');
    await page.getByPlaceholder('Your Name').fill('Nora Newcomer');
    await page.getByPlaceholder('Team Name').fill('Nora Team');
    await page.getByPlaceholder('name@company.example').fill(email);
    await page.getByPlaceholder('Password').fill(password);
    await page.getByRole('button', { name: 'Create Account' }).click();
    await page.waitForURL('/auth/confirm-email');
  }
  await page.goto('/auth/forgot-password');
  await page.getByPlaceholder('Email').fill(people.owner.email);
  await page.getByRole('button', { name: 'Email Password Reset' }).click();
  await signIn(page, people.owner);
  await page.goto(`/teams/${slug}/members`);
  await page.getByRole('button', { name: 'Invite Member' }).click();
  await page.locator('input[name="email"]').fill(mail('invited'));
  await page.getByRole('button', { name: 'Invite', exact: true }).click();
  await expect(page.getByText('Invitation sent!')).toBeVisible();
  // The last column is outside of the first view on a phone. The table scrolls, not the page.
  await checkPage(page, 'members-invited');
  // A person can read all of a long email on a phone.
  await page.setViewportSize({ width: 390, height: 780 });
  const invited = page.getByText(mail('invited'), { exact: true });
  await invited.scrollIntoViewIfNeeded();
  const isCut = await invited.evaluate((node) => {
    const cell = node.closest('td')!;
    const text = node.getBoundingClientRect();
    return (
      cell.scrollWidth > cell.clientWidth ||
      text.right > cell.getBoundingClientRect().right
    );
  });
  expect(isCut).toBe(false);
  await page.setViewportSize({ width: 1440, height: 900 });

  const mails = [
    ...(await mailsTo(newcomer, 1)),
    ...(await mailsTo(people.owner.email, 2)),
    ...(await mailsTo(mail('invited'), 1)),
  ];
  for (const { subject, html, from } of mails) {
    expect(from.Name).toBe('ProofLead');
    await page.setContent(html);
    const text = `${subject}\n${await page.evaluate(
      () => document.title + document.body.innerText
    )}`;
    expect(text).toContain('ProofLead');
    expect(text).not.toMatch(FORBIDDEN);
    expect(html).toContain('#181311');
    if (process.env.E2E_SCREENS)
      await page.screenshot({
        path: `${process.env.E2E_SCREENS}/mail-${mails.findIndex((mail) => mail.html === html) + 1}.png`,
      });
  }
});
