import { api } from '@/lib/api';
import { isEmailAllowed } from '@/lib/email/utils';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { requireSession } from '@/lib/session';
import { updateAccountSchema, validateWithSchema } from '@/lib/zod';
import { getUser, updateUser } from 'models/user';

// An avatar of 2 MB is longer as text.
export const config = { api: { bodyParser: { sizeLimit: '3mb' } } };

export default api({
  PUT: async (req, res) => {
    const session = await requireSession(req, res);
    const data = validateWithSchema(updateAccountSchema, req.body);
    const { email } = data;

    if (email) {
      if (env.confirmEmail) {
        throw new ApiError(400, 'Email change is not allowed.');
      }
      if (!isEmailAllowed(email)) {
        throw new ApiError(400, 'Please use your work email.');
      }
      const user = await getUser({ email });
      if (user && user.id !== session.user.id) {
        throw new ApiError(400, 'Email already in use.');
      }
    }

    await updateUser({
      where: { id: session.user.id },
      // Nobody confirmed the new address.
      data: {
        ...data,
        ...(email && email !== session.user.email && { emailVerified: null }),
      },
    });
    res.status(204).end();
  },
});
