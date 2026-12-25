import { api } from '@/lib/api';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { requireSession } from '@/lib/session';
import { deleteSessionSchema, validateWithSchema } from '@/lib/zod';

// Ends one session of this person.
export default api({
  DELETE: async (req, res) => {
    const { user } = await requireSession(req, res);
    const { id } = validateWithSchema(deleteSessionSchema, req.query);
    const { count } = await prisma.session.deleteMany({
      where: { id, userId: user.id },
    });
    if (!count) {
      throw new ApiError(404, 'Not found.');
    }
    res.status(204).end();
  },
});
