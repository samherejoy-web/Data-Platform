/* The details, the company groups, the global centres, the filter groups and the staff page. */
import { type Page, expect } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { clearSearch } from '../support/real-core';
import { checkPage, seriousIssues } from './support/page-checks';
import { importPeople } from './support/people';
import {
  ids,
  origin,
  rowsOf,
  signIn,
  staffTest as test,
  startAdmin,
} from './support/staff';

test.use({ actionTimeout: 10_000 });
startAdmin({ search: true });
test.afterAll(async () => {
  await clearSearch();
});

const SLUG = 'group-team';
const PAGE = `/teams/${SLUG}/search`;
const HEADER = [
  ...['first_name', 'last_name', 'title', 'primary_email', 'country'],
  ...['company_name', 'website', 'company_country', 'industry'],
  ...['employee_count', 'parent_domain'],
];
const person = (
  name: string,
  company: string,
  land: string,
  industry: string,
  size: number,
  parent = ''
) =>
  [
    ...[name, 'Tester', 'CTO', `${name}@${company}.example`, 'India'],
    ...[`${company} Ltd`, `${company}.example`, land, industry, size, parent],
  ].join(',');
const people = [
  person('asha', 'topco', 'United States', 'Banking', 9000),
  person('ben', 'indiaunit', 'India', 'Banking', 700, 'topco.example'),
  person('cara', 'codeunit', 'India', 'IT Services', 60, 'topco.example'),
  person('dev', 'localfirm', 'India', 'Banking', 40),
];

const total = (page: Page, text: string) =>
  expect(
    page.getByRole('status').filter({ hasText: new RegExp(`^${text}$`) })
  ).toBeVisible();
const filters = (page: Page) =>
  page.getByRole('list', { name: 'Filters', exact: true });

test('the details show the values, the group and the signals', async ({
  page,
}) => {
  test.setTimeout(180_000);
  const team = await prisma.team.create({
    data: { name: 'Group team', slug: SLUG },
  });
  for (const role of ['operations', 'support'] as const)
    await prisma.teamMember.create({
      data: { teamId: team.id, userId: ids[role], role: 'MEMBER' },
    });
  await signIn(page, 'operations');
  await importPeople(page, HEADER, people);
  await expect
    .poll(
      async () => {
        const answer = await page.request.post(
          '/api/core/v1/search/company/total',
          {
            headers: { origin, 'x-account-id': team.id },
            data: {
              filters: {
                all: [
                  {
                    field: 'global_centre',
                    op: 'is',
                    values: ['in_house', 'service_company'],
                  },
                ],
              },
            },
          }
        );
        return (await answer.json()).total;
      },
      { timeout: 60_000 }
    )
    .toBe(2);
  // The people come to the index after their companies.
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
    .toBe(4);

  await page.goto(PAGE);
  await total(page, '4 people');
  await page.getByRole('button', { name: /^Details of Ben/i }).click();
  const panel = page.getByRole('dialog', { name: 'Person' });
  await expect(panel.getByText(/b•••@indiaunit\.example/)).toBeVisible();
  const group = panel.getByRole('list', { name: 'Company group' });
  await expect(group).toContainText('topco Ltd');
  await expect(panel.getByText(/no signals/)).toBeVisible();
  expect(await seriousIssues(page)).toEqual([]);

  // The parent opens in the same panel, with the units below it.
  await group.getByRole('button', { name: 'topco Ltd' }).click();
  const parent = page.getByRole('dialog', { name: 'Company' });
  await expect(
    parent.getByRole('list', { name: 'Company group' })
  ).toContainText('codeunit Ltd');
  await parent.getByRole('button', { name: 'The full group' }).click();
  await expect(parent).toBeHidden();
  await expect(filters(page)).toContainText('topco Ltd');
  await total(page, '3 people');

  await page.getByRole('button', { name: /^Details of Asha/i }).click();
  await panel.getByRole('button', { name: 'This unit' }).click();
  await total(page, '1 person');
  await checkPage(page, 'search-company');
});

test('a person makes a group in a group', async ({ page }) => {
  await signIn(page, 'support');
  await page.goto(PAGE);
  await total(page, '4 people');
  await page.getByRole('button', { name: 'Add group' }).click();
  const outer = page.getByRole('group', { name: 'Add group' });
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await outer.getByRole('button', { name: 'Apply group' }).click();
  await expect(outer.getByRole('alert')).toBeVisible();

  const add = async (field: string, value: string) => {
    const dialog = page.getByRole('group', { name: 'Add filter' });
    await dialog
      .getByLabel('Field', { exact: true })
      .selectOption({ label: field });
    await dialog.getByRole('button', { name: new RegExp(`^${value}`) }).click();
    await dialog.getByRole('button', { name: 'Apply' }).click();
    await expect(dialog).toBeHidden();
  };
  await outer.getByRole('button', { name: 'Add filter' }).click();
  await add('Company name', 'topco Ltd');
  await outer.getByRole('button', { name: 'Add group' }).click();
  const inner = page.getByRole('group', { name: 'Add group' }).last();
  await inner.getByLabel('Records must match').selectOption('all');
  // Three levels are the limit.
  await expect(inner.getByRole('button', { name: 'Add group' })).toHaveCount(0);
  await inner.getByRole('button', { name: 'Add filter' }).click();
  await add('Company name', 'localfirm Ltd');
  await inner.getByRole('button', { name: 'Apply group' }).click();
  await expect(outer).toContainText('localfirm Ltd');
  expect(await seriousIssues(page)).toEqual([]);
  await outer.getByRole('button', { name: 'Apply group' }).click();
  await total(page, '2 people');

  // The token of a group opens the group again.
  await filters(page)
    .getByRole('button', { name: /^(?!Remove).*topco/ })
    .click();
  const change = page.getByRole('group', { name: 'Change group' });
  await change.getByRole('button', { name: /^Remove.*localfirm/ }).click();
  await change.getByRole('button', { name: 'Apply group' }).click();
  await total(page, '1 person');
});

test('the global centres hide service companies until a person asks', async ({
  page,
}) => {
  await signIn(page, 'support');
  await page.goto(`/teams/${SLUG}/centres`);
  await total(page, '1 company');
  const rows = rowsOf(page, 'Companies');
  await expect(rows.first()).toContainText('indiaunit Ltd');
  await expect(rows.first()).toContainText('Global centre');
  // The label must not push the name out of the cell.
  const name = rows.first().getByRole('button', { name: /indiaunit Ltd/ });
  expect((await name.boundingBox())?.width).toBeGreaterThan(50);
  await expect(page.getByText(/parent company in a different/)).toBeVisible();
  await page.getByLabel(/^Show IT and staff/).check();
  await total(page, '2 companies');
  await expect(rows.filter({ hasText: 'codeunit' })).toContainText(
    'Service company'
  );
  await page.getByLabel('Employees', { exact: true }).selectOption('500');
  await total(page, '1 company');
  await checkPage(page, 'centres');
});

test('the staff change a logo and a parent, and undo it', async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page, 'superadmin');
  await page.goto('/admin/companies');
  // The worker of this test has no address of a data source, so the list is empty.
  await expect(page.getByText('No sources')).toBeVisible();
  const find = async (domain: string) => {
    await page.getByLabel('Domain of a company').fill(domain);
    await page.getByRole('button', { name: 'Find' }).click();
  };
  await find('missing.example');
  await expect(page.getByText(/no company with this domain/)).toBeVisible();
  await find('localfirm.example');
  await expect(
    page.getByRole('heading', { name: 'localfirm Ltd' })
  ).toBeVisible();
  const square =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><path d="M0 0h8v8H0z"/></svg>';
  await page.getByLabel('Image').setInputFiles({
    name: 'logo.svg',
    mimeType: 'image/svg+xml',
    buffer: Buffer.from(square),
  });
  await expect(page.getByRole('button', { name: 'Remove logo' })).toBeVisible();
  await expect(page.locator('main img[src*="/v1/logos/"]')).toBeVisible();

  await page.getByLabel('Domain of the parent').fill('topco.example');
  await page.getByLabel('Reason').fill('The annual report says this');
  await page.getByRole('button', { name: 'Save the parent' }).click();
  await expect(page.getByText('Now: topco Ltd (Subsidiary)')).toBeVisible();
  await checkPage(page, 'admin-companies');
  await page.getByRole('button', { name: 'Undo the last change' }).click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByLabel('Reason').fill('The report was wrong');
  await dialog.getByRole('button', { name: 'Undo the change' }).click();
  await expect(page.getByText('Now: no parent company')).toBeVisible();
});

test('the other staff roles cannot open the companies page', async ({
  page,
}) => {
  await signIn(page, 'finance');
  const answer = await page.goto('/admin/companies');
  expect(answer?.status()).not.toBe(200);
});
