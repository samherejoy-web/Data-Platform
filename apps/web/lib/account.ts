import type { Prisma } from '@prisma/client';

// Locks the row of an account. Each change of a password or an owner does this first, so two such
// changes wait for each other and cannot block each other.
export const lockUser = async (
  tx: Prisma.TransactionClient,
  where: { id: string } | { email: string }
) => {
  const [row] =
    'id' in where
      ? await tx.$queryRaw<{ password: string | null }[]>`
          SELECT "password" FROM "User" WHERE "id" = ${where.id} FOR UPDATE`
      : await tx.$queryRaw<{ password: string | null }[]>`
          SELECT "password" FROM "User" WHERE "email" = ${where.email} FOR UPDATE`;
  return row;
};

// Ends all sessions, linked accounts and open links. Call it when the owner of the email is known,
// and after the change of the user row.
export const endOldAccess = async (
  tx: Prisma.TransactionClient,
  email: string
) => {
  await tx.passwordReset.deleteMany({ where: { email } });
  await tx.verificationToken.deleteMany({ where: { identifier: email } });
  await tx.session.deleteMany({ where: { user: { email } } });
  await tx.account.deleteMany({ where: { user: { email } } });
};

// The person showed that the email is theirs, but the password can be from a stranger.
export const giveToOwner = async (
  tx: Prisma.TransactionClient,
  email: string
) => {
  const { count } = await tx.user.updateMany({
    where: { email, emailVerified: null },
    data: { password: null, emailVerified: new Date() },
  });
  if (count) await endOldAccess(tx, email);
};

// Saves a new password. The open reset links and all sessions except `keep` end at the same time.
// The session `keep` loses its second factor.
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
  await tx.staffSession.deleteMany({
    where: { session: { userId: user.id } },
  });
};
