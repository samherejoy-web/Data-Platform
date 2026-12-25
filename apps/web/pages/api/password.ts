import { lockUser, savePassword } from '@/lib/account';
import { api } from '@/lib/api';
import { hashPassword, verifyPassword } from '@/lib/auth';
import { ApiError } from '@/lib/errors';
import { limit, passwordWork } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { requireSession } from '@/lib/session';
import { updatePasswordSchema, validateWithSchema } from '@/lib/zod';

const wrongPassword = () =>
  new ApiError(400, 'Your current password is incorrect', 'wrong_password');

export default api({
  PUT: async (req, res) => {
    const session = await requireSession(req, res);
    const { currentPassword, newPassword } = validateWithSchema(
      updatePasswordSchema,
      req.body
    );
    await limit(req, res, 'password', session.user.id);

    const user = await prisma.user.findUniqueOrThrow({
      where: { id: session.user.id },
    });
    const hash = await passwordWork(
      req,
      'password',
      user.id,
      async (address) => {
        const correct = await verifyPassword(
          currentPassword,
          user.password,
          address
        );
        if (!user.password || !correct) throw wrongPassword();
        return hashPassword(newPassword, address);
      }
    );
    await prisma.$transaction(async (tx) => {
      const now = await lockUser(tx, { id: user.id });
      // A reset during the check has a new password already, and it ended this session.
      if (now?.password !== user.password) throw wrongPassword();
      if (!(await tx.session.count({ where: { id: session.id } })))
        throw new ApiError(401, 'Sign in to continue.');
      await savePassword(tx, user.email, hash, session.id);
    });
    res.json({ data: {} });
  },
});
