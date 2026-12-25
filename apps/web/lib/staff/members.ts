import type { Prisma, StaffRole } from '@prisma/client';
import { ApiError } from '../errors';
import { prisma } from '../prisma';
import { type Staff, checkStaff, databaseTime, findStaff } from './guard';

type Tx = Prisma.TransactionClient;

// Runs one change of a member at a time, also with scripts/staff-grant.mts. The rights of the
// caller are read again after the wait, because the change before can remove them.
const asSuperadmin = async <T>(
  caller: Staff,
  work: (tx: Tx) => Promise<T>
): Promise<T> => {
  try {
    return await prisma.$transaction(async (tx) => {
      await tx.$executeRaw`
        SELECT pg_advisory_xact_lock(hashtext('prooflead.staff'))`;
      checkStaff(await findStaff(tx, caller.sessionId), ['superadmin']);
      return work(tx);
    });
  } catch (error) {
    // The trigger of StaffMember in the database.
    if (String(error).includes('last_superadmin')) {
      throw new ApiError(
        409,
        'One active superadmin must stay.',
        'last_superadmin'
      );
    }
    throw error;
  }
};

// Ends the second factor of a person. Without a confirmed second factor, the login sessions end
// too: a session from before could be stolen, and could make the second factor.
const endAccess = (tx: Tx, userId: string, hasFactor: boolean) =>
  hasFactor
    ? tx.staffSession.deleteMany({ where: { session: { userId } } })
    : tx.session.deleteMany({ where: { userId } });

const getMember = async (tx: Tx, userId: string) => {
  const member = await tx.staffMember.findUnique({ where: { userId } });
  if (!member) throw new ApiError(404, 'Not found.');
  return member;
};

export type MemberChange = { role: StaffRole } | { disabled: boolean };

export const changeMember = (
  caller: Staff,
  userId: string,
  change: MemberChange,
  reason: string
) =>
  asSuperadmin(caller, async (tx) => {
    const member = await getMember(tx, userId);
    const before = { role: member.role, disabled: Boolean(member.disabledAt) };
    const after = { ...before, ...change };
    if (after.role === before.role && after.disabled === before.disabled) {
      return after;
    }
    const isRole = 'role' in change;
    await tx.staffMember.update({
      where: { userId },
      data: isRole
        ? { role: change.role }
        : { disabledAt: change.disabled ? await databaseTime(tx) : null },
    });
    await endAccess(tx, userId, Boolean(member.totpConfirmedAt));
    await tx.staffEvent.create({
      data: {
        actor: caller.userId,
        action: isRole
          ? 'role_changed'
          : change.disabled
            ? 'disabled'
            : 'enabled',
        target: userId,
        before,
        after,
        reason,
      },
    });
    return after;
  });

// Removes the second factor. All login sessions end too, so a stolen session cannot make the new
// second factor.
export const resetSecondFactor = (
  caller: Staff,
  userId: string,
  reason: string
) =>
  asSuperadmin(caller, async (tx) => {
    await getMember(tx, userId);
    // This waits for a check of a code. The delete then sees the session that the check made.
    await tx.staffMember.update({
      where: { userId },
      data: {
        totpSecretEnc: null,
        totpConfirmedAt: null,
        lastStep: null,
        recoveryHashes: [],
        failedAt: [],
        lockedUntil: null,
      },
    });
    await tx.session.deleteMany({ where: { userId } });
    await tx.staffEvent.create({
      data: {
        actor: caller.userId,
        action: 'second_factor_reset',
        target: userId,
        reason,
      },
    });
  });

export const listMembers = async () => {
  const members = await prisma.staffMember.findMany({
    select: {
      userId: true,
      role: true,
      totpConfirmedAt: true,
      disabledAt: true,
      user: { select: { name: true, email: true } },
    },
    orderBy: { createdAt: 'asc' },
  });
  return members.map(({ user, totpConfirmedAt, ...member }) => ({
    ...member,
    ...user,
    hasSecondFactor: Boolean(totpConfirmedAt),
  }));
};
