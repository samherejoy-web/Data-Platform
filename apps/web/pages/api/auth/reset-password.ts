import { api } from '@/lib/api';
import { hashPassword } from '@/lib/auth';
import { ApiError } from '@/lib/errors';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { savePassword } from '@/lib/session';
import { resetPasswordSchema, validateWithSchema } from '@/lib/zod';

const badToken = () =>
  new ApiError(
    422,
    'This link is not valid or is too old. Ask for a new link.',
    'bad_token'
  );

export default api({
  POST: async (req, res) => {
    const { token, password } = validateWithSchema(
      resetPasswordSchema,
      req.body
    );
    await limit(req, res, 'reset');

    const reset = await prisma.passwordReset.findUnique({ where: { token } });
    if (!reset || reset.expiresAt < new Date()) {
      throw badToken();
    }

    const hash = await hashPassword(password);
    await prisma.$transaction(async (tx) => {
      // Two requests with one token can come at the same time. Only one of them deletes the row.
      const used = await tx.passwordReset.deleteMany({ where: { token } });
      if (!used.count) throw badToken();
      await savePassword(tx, reset.email, hash);
    });

    res.json({ data: {} });
  },
});
