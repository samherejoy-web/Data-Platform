import { randomUUID } from 'node:crypto';
import type { StaffRole, Role as TeamRole } from '@prisma/client';
import { SignJWT, importPKCS8 } from 'jose';
import { prisma } from '@/lib/prisma';

const LIFETIME_SECONDS = 60;

let key: ReturnType<typeof importPKCS8> | undefined;

const loadKey = async () => {
  // The text "\n" counts as a line break, so that the key fits on one line.
  const pem = process.env.PL_TOKEN_PRIVATE_KEY?.replace(/\\n/g, '\n');
  if (!pem) {
    throw new Error('Set PL_TOKEN_PRIVATE_KEY');
  }
  return importPKCS8(pem, 'EdDSA');
};

// Throws if the key is missing or has a different type.
export const checkSigningKey = async () => {
  await (key ??= loadKey());
};

// True if there is no second superadmin who could approve a change. The core service then permits
// a delay in place of the second person. Read it for each token, because it can change.
const isSoleSuperadmin = async (staff: StaffRole | null, mfa: boolean) =>
  staff === 'superadmin' &&
  mfa &&
  (await prisma.staffMember.count({
    where: { role: 'superadmin', disabledAt: null },
  })) === 1;

// Signs one token for one call to the core service. Never send it to the browser.
export const mintCoreToken = async (input: {
  userId: string;
  accountId: string | null;
  role: TeamRole | null;
  // The core service has the same names.
  staff: StaffRole | null;
  mfa: boolean;
  // A staff member looks at the pages of this account. The core service checks the open view.
  view?: boolean;
}): Promise<string> => {
  key ??= loadKey();
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    acc: input.accountId,
    role: input.role?.toLowerCase() ?? null,
    staff: input.staff,
    mfa: input.mfa,
    view: input.view ?? false,
    sole: await isSoleSuperadmin(input.staff, input.mfa),
  })
    .setProtectedHeader({ alg: 'EdDSA' })
    .setIssuer('prooflead-web')
    .setAudience('prooflead-core')
    .setSubject(input.userId)
    .setJti(randomUUID())
    .setIssuedAt(now)
    .setExpirationTime(now + LIFETIME_SECONDS)
    .sign(await key);
};
