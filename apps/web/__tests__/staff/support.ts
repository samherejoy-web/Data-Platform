import type { StaffRole } from '@prisma/client';
import { hashPassword } from '@/lib/auth';
import { prisma } from '@/lib/prisma';
import { hashToken } from '@/lib/session-adapter';
import { createUser, sessionCookie } from '../core/support';
import { type CallOptions, call, route } from '../support';

// Loads the code late, so that a test can start before the code exists.
/* eslint-disable @typescript-eslint/no-require-imports */
export const totp = (): typeof import('@/lib/staff/totp') =>
  require('@/lib/staff/totp');
export const guard = (): typeof import('@/lib/staff/guard') =>
  require('@/lib/staff/guard');
/* eslint-enable */

export const PASSWORD = 'the-old-password';
let passwordHash: Promise<string> | undefined;

export const createStaff = async (role: StaffRole) => {
  const user = await createUser();
  await prisma.user.update({
    where: { id: user.id },
    data: { password: await (passwordHash ??= hashPassword(PASSWORD)) },
  });
  await prisma.staffMember.create({ data: { userId: user.id, role } });
  return user;
};

// A member with a second factor. The test knows the secret.
export const createStaffWithFactor = async (role: StaffRole) => {
  const user = await createStaff(role);
  const secret = totp().newSecret();
  await prisma.staffMember.update({
    where: { userId: user.id },
    data: {
      totpSecretEnc: totp().encryptSecret(secret, user.id),
      totpConfirmedAt: new Date(),
    },
  });
  return { ...user, secret };
};

export const sessionOf = (cookie: string) =>
  prisma.session.findUnique({
    where: { sessionToken: hashToken(cookie.split('=')[1]) },
    include: { staffSession: true },
  });

// Signs in with a second factor that ends at `expiresAt`.
export const activeCookie = async (
  userId: string,
  expiresAt = new Date(Date.now() + 60_000)
) => {
  const cookie = await sessionCookie(userId);
  const { id } = (await sessionOf(cookie))!;
  await prisma.staffSession.create({ data: { sessionId: id, expiresAt } });
  return cookie;
};

// The code of the present time step, or of a step near it.
export const codeNow = (secret: Buffer, offset = 0) =>
  totp().codeAt(secret, totp().stepOf(new Date()) + offset);

export const wrongCode = (secret: Buffer) => {
  const good = [-2, -1, 0, 1, 2].map((offset) => codeNow(secret, offset));
  return ['000000', '111111', '222222', '333333', '444444', '555555'].find(
    (code) => !good.includes(code)
  ) as string;
};

export const staffCall = (
  name: string,
  cookie: string,
  options: CallOptions = {}
) => call(route(`staff/${name}`), { cookie, ...options });

export const post = (name: string, cookie: string, body: unknown = {}) =>
  staffCall(name, cookie, { method: 'POST', body });

export const startSetup = (cookie: string, password: unknown = PASSWORD) =>
  post('second-factor/start', cookie, { password });

export const stateOf = async (cookie: string) =>
  (await staffCall('me', cookie)).json.data?.secondFactor;

// The cookie that a reply sets.
export const newCookie = (reply: {
  headers: { 'set-cookie'?: string[] };
}): string => {
  const cookies = reply.headers['set-cookie'] ?? [];
  expect(cookies).toHaveLength(1);
  return cookies[0].split(';')[0];
};
