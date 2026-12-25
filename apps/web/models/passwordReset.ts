import type { Prisma } from '@prisma/client';
import { prisma } from '@/lib/prisma';
import { generateToken } from '@/lib/server-common';

// Returns the token of a new link. The link is valid for one hour.
export const createPasswordReset = async (
  email: string,
  db: Prisma.TransactionClient = prisma
) => {
  const token = generateToken();
  await db.passwordReset.create({
    data: { email, token, expiresAt: new Date(Date.now() + 60 * 60 * 1000) },
  });
  return token;
};
