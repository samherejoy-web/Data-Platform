import { afterReply, api } from '@/lib/api';
import { sendConfirmation } from '@/lib/email/sendVerificationEmail';
import { limit } from '@/lib/limits';
import { emailSchema, validateWithSchema } from '@/lib/zod';
import { getUser } from 'models/user';

export default api({
  POST: async (req, res) => {
    const { email } = validateWithSchema(emailSchema, req.body);
    await limit(req, res, 'resend', email);

    // The answer must not show if the account exists.
    res.json({ data: {} });
    afterReply(async () => {
      const user = await getUser({ email });
      if (user && !user.emailVerified) await sendConfirmation(user);
    });
  },
});
