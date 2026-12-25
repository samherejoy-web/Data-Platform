import type { Prisma } from '@prisma/client';
import type { NextApiRequest, NextApiResponse } from 'next';
import { renderSVG } from 'uqr';
import { lockUser } from '../account';
import { verifyPassword } from '../auth';
import { currentBrand } from '../brand';
import { ApiError } from '../errors';
import { limit, passwordWork } from '../limits';
import { prisma } from '../prisma';
import { rotateSession } from '../session';
import { type Staff, databaseTime } from './guard';
import {
  decryptSecret,
  encryptSecret,
  findStep,
  hashRecoveryCode,
  newRecoveryCodes,
  newSecret,
  setupAddress,
  toBase32,
} from './totp';

type Tx = Prisma.TransactionClient;

const MINUTE = 60 * 1000;
const WINDOW = 15 * MINUTE;
const MAX_WRONG = 5;
const ACTIVE = 12 * 60 * MINUTE;

// Locks the member, so that the requests of one person run one after the other. The account comes
// first, because a password change locks it too. The time is from the database, after the wait.
const lockMember = async (tx: Tx, userId: string) => {
  const account = await lockUser(tx, { id: userId });
  await tx.$queryRaw`
    SELECT 1 FROM "StaffMember" WHERE "userId" = ${userId} FOR UPDATE`;
  const member = await tx.staffMember.findUnique({ where: { userId } });
  if (!member || member.disabledAt) throw new ApiError(404, 'Not found.');
  return { member, password: account?.password, now: await databaseTime(tx) };
};

type Attempt = {
  userId: string;
  code: string;
  // The state that the second factor must have.
  confirmed: boolean;
};

// Uses a code one time. Returns the refusal and does not throw it, because the count of the wrong
// codes must stay in the database.
const tryCode = async (
  tx: Tx,
  res: NextApiResponse,
  { userId, code, confirmed }: Attempt
): Promise<{ now: Date } | ApiError> => {
  const { member, now } = await lockMember(tx, userId);
  if (!member.totpSecretEnc || Boolean(member.totpConfirmedAt) !== confirmed) {
    return new ApiError(
      409,
      confirmed
        ? 'Set up the second factor first.'
        : member.totpConfirmedAt
          ? 'You have a second factor already.'
          : 'Start the setup of the second factor first.'
    );
  }
  if (member.lockedUntil && member.lockedUntil > now) {
    const wait = Math.ceil((+member.lockedUntil - +now) / 1000);
    res.setHeader('Retry-After', wait);
    return new ApiError(429, 'Too many wrong codes. Try again later.');
  }

  const save = (data: Prisma.StaffMemberUpdateInput) =>
    tx.staffMember.update({ where: { userId }, data });
  const digits = code.replace(/\s/g, '');
  // A recovery code does not need the secret, so it works also if PL_TOTP_KEY is lost.
  const step =
    digits.length === 6
      ? findStep(decryptSecret(member.totpSecretEnc, userId), digits, now)
      : undefined;
  if (step !== undefined && step > (member.lastStep ?? 0)) {
    await save({ lastStep: step });
    return { now };
  }
  const hash = hashRecoveryCode(code);
  if (member.recoveryHashes.includes(hash)) {
    await save({
      recoveryHashes: member.recoveryHashes.filter((item) => item !== hash),
    });
    await tx.staffEvent.create({
      data: { actor: userId, action: 'recovery_code_used', target: userId },
    });
    return { now };
  }

  const failedAt = [
    ...member.failedAt.filter((time) => +time > +now - WINDOW),
    now,
  ];
  await save(
    failedAt.length < MAX_WRONG
      ? { failedAt }
      : { failedAt: [], lockedUntil: new Date(+now + WINDOW) }
  );
  const message = 'This code does not work. Wait for the next code.';
  return new ApiError(422, message, 'wrong_code', { code: message });
};

// Uses the code, then does the work in the same transaction. If the work fails, the code stays
// good. If the code is wrong, the count stays.
const withCode = async <T>(
  res: NextApiResponse,
  attempt: Attempt,
  work: (tx: Tx, now: Date) => Promise<T>
) => {
  const result = await prisma.$transaction(
    async (tx) => {
      const used = await tryCode(tx, res, attempt);
      return used instanceof ApiError
        ? used
        : { value: await work(tx, used.now) };
    },
    // Requests of one person wait for each other.
    { maxWait: 10_000, timeout: 10_000 }
  );
  if (result instanceof ApiError) throw result;
  return result.value;
};

// Opens the second factor for this login session. The session gets a new token, so a copy of the
// cookie from before has no staff rights. Call the result after the transaction.
const activate = async (tx: Tx, req: NextApiRequest, now: Date) => {
  const { id: sessionId, send } = await rotateSession(tx, req);
  const expiresAt = new Date(+now + ACTIVE);
  await tx.staffSession.upsert({
    where: { sessionId },
    create: { sessionId, expiresAt },
    update: { expiresAt },
  });
  return send;
};

const wrongPassword = () => {
  const message = 'This password is not correct.';
  return new ApiError(400, message, 'wrong_password', { password: message });
};

// Makes a new secret. It has no use until a code confirms it. This needs the password, so a stolen
// login session cannot make the second factor.
export const startSetup = async (
  req: NextApiRequest,
  res: NextApiResponse,
  { userId }: Staff,
  password: string
) => {
  await limit(req, res, 'password', userId);
  const { password: hash } = await prisma.user.findUniqueOrThrow({
    where: { id: userId },
    select: { password: true },
  });
  if (!hash) {
    throw new ApiError(
      409,
      'You have no password. Sign out and use "Forgot your password?" to make one.',
      'no_password'
    );
  }
  const correct = await passwordWork(req, 'password', userId, (address) =>
    verifyPassword(password, hash, address)
  );
  if (!correct) throw wrongPassword();
  // The app on the phone shows this name. Read it before the transaction, because it can wait.
  const brand = await currentBrand();
  return prisma.$transaction(async (tx) => {
    const { member, password: current } = await lockMember(tx, userId);
    // A different request changed the password during the check.
    if (current !== hash) throw wrongPassword();
    if (member.totpConfirmedAt) {
      throw new ApiError(409, 'You have a second factor already.');
    }
    const secret = newSecret();
    const { user } = await tx.staffMember.update({
      where: { userId },
      data: { totpSecretEnc: encryptSecret(secret, userId), lastStep: null },
      select: { user: { select: { email: true } } },
    });
    return {
      secret: toBase32(secret),
      qr: renderSVG(setupAddress(secret, brand.name, user.email)),
    };
  });
};

export const confirmSetup = async (
  req: NextApiRequest,
  res: NextApiResponse,
  { userId }: Staff,
  code: string
) => {
  const recoveryCodes = newRecoveryCodes();
  const send = await withCode(
    res,
    { userId, code, confirmed: false },
    async (tx, now) => {
      await tx.staffMember.update({
        where: { userId },
        data: {
          totpConfirmedAt: now,
          recoveryHashes: recoveryCodes.map(hashRecoveryCode),
        },
      });
      await tx.staffEvent.create({
        data: { actor: userId, action: 'second_factor_set', target: userId },
      });
      return activate(tx, req, now);
    }
  );
  send(res);
  return recoveryCodes;
};

export const checkCode = async (
  req: NextApiRequest,
  res: NextApiResponse,
  { userId }: Staff,
  code: string
) => {
  const send = await withCode(
    res,
    { userId, code, confirmed: true },
    (tx, now) => activate(tx, req, now)
  );
  send(res);
};

// Uses a code and changes nothing else.
export const spendCode = (res: NextApiResponse, userId: string, code: string) =>
  withCode(res, { userId, code, confirmed: true }, async () => undefined);
