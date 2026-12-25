import { randomUUID } from 'node:crypto';
import type { Role as TeamRole } from '@prisma/client';
import { SignJWT, importPKCS8 } from 'jose';

// The staff roles of the core service.
export type StaffRole =
  | 'superadmin'
  | 'support'
  | 'operations'
  | 'finance'
  | 'compliance';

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

// Signs one token for one call to the core service. Never send it to the browser.
export const mintCoreToken = async (input: {
  userId: string;
  accountId: string | null;
  role: TeamRole | null;
  staff: StaffRole | null;
  mfa: boolean;
}): Promise<string> => {
  key ??= loadKey();
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    acc: input.accountId,
    role: input.role?.toLowerCase() ?? null,
    staff: input.staff,
    mfa: input.mfa,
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
