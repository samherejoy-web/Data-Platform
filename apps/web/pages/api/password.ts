import { api } from '@/lib/api';
import { hashPassword, verifyPassword } from '@/lib/auth';
import { ApiError } from '@/lib/errors';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { requireSession, savePassword } from '@/lib/session';
import { updatePasswordSchema, validateWithSchema } from '@/lib/zod';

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
    if (
      !user.password ||
      !(await verifyPassword(currentPassword, user.password))
    ) {
      throw new ApiError(
        400,
        'Your current password is incorrect',
        'wrong_password'
      );
    }

    const hash = await hashPassword(newPassword);
    await prisma.$transaction((tx) =>
      savePassword(tx, user.email, hash, session.id)
    );
    res.json({ data: {} });
  },
});
