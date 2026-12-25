import { randomBytes } from 'node:crypto';
import type { Prisma } from '@prisma/client';
import type {
  GetServerSidePropsContext,
  NextApiRequest,
  NextApiResponse,
} from 'next';
import { getServerSession } from 'next-auth/next';
import { ApiError } from './errors';
import {
  SECURE_COOKIE,
  SESSION_COOKIE,
  SESSION_MAX_AGE,
  authOptions,
} from './nextAuth';
import { prisma } from './prisma';
import { hashToken } from './session-adapter';

type Request = NextApiRequest | GetServerSidePropsContext['req'];
type Response = NextApiResponse | GetServerSidePropsContext['res'];

// `session.id` is the ID of the row in the table Session. It stays the same until the session ends.
export const getSession = (req: Request, res: Response) =>
  getServerSession(req, res, authOptions);

export const requireSession = async (req: Request, res: Response) => {
  const session = await getSession(req, res);
  if (!session?.user?.id) {
    throw new ApiError(401, 'Sign in to continue.');
  }
  return session;
};

const setCookie = (res: Response, token: string, expires: Date) =>
  res.appendHeader(
    'Set-Cookie',
    [
      `${SESSION_COOKIE}=${token}`,
      'Path=/',
      `Expires=${expires.toUTCString()}`,
      'HttpOnly',
      'SameSite=Lax',
      ...(SECURE_COOKIE ? ['Secure'] : []),
    ].join('; ')
  );

// Ends the session of this browser, if there is one.
export const endSession = async (req: Request, res: Response) => {
  const token = req.cookies[SESSION_COOKIE];
  if (token) {
    await prisma.session.deleteMany({
      where: { sessionToken: hashToken(token) },
    });
  }
  setCookie(res, '', new Date(0));
};

// Call this only after the person has shown who they are. `password` is the hash that the person
// used. Returns false if a different request changed it during the check.
export const startSession = async (
  req: Request,
  res: Response,
  userId: string,
  password?: string
) => {
  await endSession(req, res);
  const token = randomBytes(32).toString('hex');
  const expires = new Date(Date.now() + SESSION_MAX_AGE * 1000);
  const made = await prisma.$transaction(async (tx) => {
    // savePassword changes this row first, so it waits, or this transaction sees the new hash.
    const [row] = await tx.$queryRaw<{ password: string | null }[]>`
      SELECT "password" FROM "User" WHERE "id" = ${userId} FOR UPDATE`;
    if (password !== undefined && row?.password !== password) return false;
    await tx.session.create({
      data: { sessionToken: hashToken(token), userId, expires },
    });
    return true;
  });
  if (!made) return false;
  res.removeHeader('Set-Cookie');
  setCookie(res, token, expires);
  return true;
};

// Ends all sessions and the open links of an account. Call it when the owner of the email is known.
export const endOldAccess = async (
  tx: Prisma.TransactionClient,
  email: string
) => {
  await tx.passwordReset.deleteMany({ where: { email } });
  await tx.verificationToken.deleteMany({ where: { identifier: email } });
  await tx.session.deleteMany({ where: { user: { email } } });
};

// Saves a new password. The open reset links and all sessions except `keep` end at the same time.
export const savePassword = async (
  tx: Prisma.TransactionClient,
  email: string,
  password: string,
  keep?: string
) => {
  const user = await tx.user.update({ where: { email }, data: { password } });
  await tx.passwordReset.deleteMany({ where: { email } });
  await tx.session.deleteMany({
    where: { userId: user.id, NOT: { id: keep ?? '' } },
  });
};
