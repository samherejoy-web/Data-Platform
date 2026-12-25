// Gives a staff role to a person who has an account. This is the only way to make the first
// superadmin. The person then sets up a second factor at /admin/security.
//
// The person must sign in again after each grant until a second factor is confirmed.
//
// Usage: STAFF_NAME=NAME npm run staff:grant -- <email> <role>
// In the container: docker compose exec -e STAFF_NAME=NAME web node scripts/staff-grant.mts <email> <role>
//
// Node.js runs this file directly. It cannot load the files in lib/, because they have paths
// without an extension.
import { Prisma, PrismaClient, StaffRole } from '@prisma/client';

const [email = '', role = ''] = process.argv.slice(2);
// The history shows who ran the command.
const operator = process.env.STAFF_NAME?.trim();
const isRole = (value: string): value is StaffRole =>
  Object.keys(StaffRole).includes(value);

const grant = async (prisma: PrismaClient) => {
  if (!email || !isRole(role)) {
    return `Give an email and a role: ${Object.keys(StaffRole).join(', ')}`;
  }
  if (!operator) return 'Set STAFF_NAME to your own name.';
  const user = await prisma.user.findUnique({
    where: { email: email.toLowerCase() },
  });
  if (!user) return 'No account has this email. The person must sign up first.';
  if (!user.emailVerified) {
    return 'This person must confirm the email first.';
  }
  await prisma.$transaction(async (tx) => {
    // The same lock as in lib/staff/members.ts.
    await tx.$executeRaw`
      SELECT pg_advisory_xact_lock(hashtext('prooflead.staff'))`;
    const userId = user.id;
    const old = await tx.staffMember.findUnique({ where: { userId } });
    const same = old?.role === role && !old.disabledAt;
    // The same rule as endAccess in lib/staff/members.ts. A stolen session must not make the
    // second factor, also when the role stays the same.
    if (!old?.totpConfirmedAt) {
      await tx.session.deleteMany({ where: { userId } });
    } else if (!same) {
      await tx.staffSession.deleteMany({ where: { session: { userId } } });
    }
    if (same) return;
    await tx.staffMember.upsert({
      where: { userId },
      create: { userId, role },
      update: { role, disabledAt: null },
    });
    await tx.staffEvent.create({
      data: {
        actor: `command:${operator}`,
        action: 'granted',
        target: userId,
        before: old
          ? { role: old.role, disabled: Boolean(old.disabledAt) }
          : Prisma.DbNull,
        after: { role, disabled: false },
      },
    });
  });
};

const main = async () => {
  const prisma = new PrismaClient();
  const problem = await grant(prisma)
    .catch((error) =>
      // An error of the database can show its address, so only the name goes out.
      String(error).includes('last_superadmin')
        ? 'This is the last active superadmin. Make another one first.'
        : `The command failed: ${error?.name}`
    )
    .finally(() => prisma.$disconnect());
  if (problem) {
    console.error(problem);
    process.exitCode = 1;
    return;
  }
  console.log(`The person has the role ${role} now.`);
};

void main();
