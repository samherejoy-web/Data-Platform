import { lockUser, savePassword } from '@/lib/account';
import { api } from '@/lib/api';
import { hashPassword } from '@/lib/auth';
import { ApiError } from '@/lib/errors';
import { limit, passwordWork } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { resetPasswordSchema, validateWithSchema } from '@/lib/zod';

const badToken = () =>
  new ApiError(
    422,
    'This link is not valid or is too old. Ask for a new link.',
    'bad_token'
  );

export default api({
  POST: async (req, res) => {
    const { token, password, name } = validateWithSchema(
      resetPasswordSchema,
      req.body
    );
    await limit(req, res, 'reset');

    const reset = await prisma.passwordReset.findUnique({ where: { token } });
    if (!reset || reset.expiresAt < new Date()) {
      throw badToken();
    }

    const hash = await passwordWork(req, 'reset', undefined, (address) =>
      hashPassword(password, address)
    );
    await prisma.$transaction(async (tx) => {
      const user = await lockUser(tx, { email: reset.email });
      // Two requests with one token can come at the same time. Only one of them deletes the row.
      const used = await tx.passwordReset.deleteMany({ where: { token } });
      if (!used.count) throw badToken();
      await savePassword(tx, reset.email, hash);
      // Without a password, the name can be from a stranger. See pages/api/auth/confirm-email.ts.
      if (name && user && user.password === null) {
        await tx.user.update({ where: { email: reset.email }, data: { name } });
      }
    });

    res.json({ data: {} });
  },
});
