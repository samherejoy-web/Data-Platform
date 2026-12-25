import type { Prisma } from '@prisma/client';
import { endOldAccess, lockUser } from '@/lib/account';
import { api } from '@/lib/api';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { confirmEmailSchema, validateWithSchema } from '@/lib/zod';
import { createPasswordReset } from 'models/passwordReset';

// The link shows that the person owns the email. Returns the next page.
const confirm = async (tx: Prisma.TransactionClient, token: string) => {
  const link = await tx.verificationToken.findUnique({ where: { token } });
  if (link) await lockUser(tx, { email: link.identifier });
  // Two requests can have the same link. Only one of them deletes the row.
  const used = await tx.verificationToken.deleteMany({ where: { token } });
  if (!link || !used.count) {
    return '/auth/login?error=token-not-found';
  }
  if (new Date() > link.expires) {
    return '/auth/resend-email-token?error=confirm-link-expired';
  }

  const email = link.identifier;
  const confirmed = await tx.user.updateMany({
    where: { email, emailVerified: null },
    data: { emailVerified: new Date() },
  });
  if (confirmed.count) {
    await endOldAccess(tx, email);
    const user = await tx.user.findUniqueOrThrow({ where: { email } });
    // The account has no password after a second sign-up, see pages/api/auth/join.ts.
    if (!user.password) {
      const reset = await createPasswordReset(email, tx);
      return `/auth/reset-password/${encodeURIComponent(reset)}`;
    }
  }
  return '/auth/login?success=email-confirmed';
};

// Only the button on the page calls this. A mail scanner opens links, but it does not click.
export default api({
  POST: async (req, res) => {
    const { token } = validateWithSchema(confirmEmailSchema, req.body);
    await limit(req, res, 'confirm');
    const next = await prisma.$transaction((tx) => confirm(tx, token));
    res.json({ data: { next } });
  },
});
