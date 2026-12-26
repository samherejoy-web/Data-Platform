/* The parts that all tests of the staff pages use. */
import type { ChildProcess } from 'node:child_process';
import { createPublicKey, randomBytes } from 'node:crypto';
import { type Page, test as base, expect } from '@playwright/test';
import type { StaffRole } from '@prisma/client';
import { prisma } from '@/lib/prisma';
import { hashToken } from '@/lib/session-adapter';
import { startCore, stopCore } from '../../support/real-core';
import { watchPolicy } from './page-checks';

export const core = '/api/core/v1/admin';
export const origin = process.env.APP_URL as string;
export const names: Record<StaffRole, string> = {
  superadmin: 'Sara Super',
  operations: 'Omar Operations',
  finance: 'Fay Finance',
  compliance: 'Cora Compliance',
  support: 'Sven Support',
};
export const ids = {} as Record<StaffRole, string>;
let service: ChildProcess;

// The rows of one table, without the header.
export const rowsOf = (page: Page, table: string) =>
  page.getByRole('table', { name: table }).locator('tbody tr');

export const signIn = async (page: Page, role: StaffRole) => {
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

export const staffTest = base.extend<{ blocked: string[] }>({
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

/** Makes one person for each role, and starts the core service for the tests of this file. */
export const startAdmin = ({ search = false } = {}) => {
  staffTest.beforeAll(async () => {
    staffTest.setTimeout(120_000);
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
    const publicKey = createPublicKey(
      process.env.E2E_TOKEN_KEY as string
    ).export({ type: 'spki', format: 'pem' }) as string;
    service = await startCore(
      Number(process.env.E2E_CORE_PORT),
      publicKey.trim().replace(/\n/g, '\\n'),
      { full: true, search }
    );
  });

  staffTest.afterAll(() => stopCore(service));
};
