import { afterReply, api } from '@/lib/api';
import { sendPasswordResetEmail } from '@/lib/email/sendPasswordResetEmail';
import { limit } from '@/lib/limits';
import { validateRecaptcha } from '@/lib/recaptcha';
import { forgotPasswordSchema, validateWithSchema } from '@/lib/zod';
import { createPasswordReset } from 'models/passwordReset';
import { getUser } from 'models/user';

const sendLink = async (email: string) => {
  const user = await getUser({ email });
  if (!user) return;
  const token = await createPasswordReset(email);
  await sendPasswordResetEmail(user, encodeURIComponent(token));
};

export default api({
  POST: async (req, res) => {
    const { email, recaptchaToken } = validateWithSchema(
      forgotPasswordSchema,
      req.body
    );
    await limit(req, res, 'forgot', email);
    await validateRecaptcha(recaptchaToken);

    // The answer must not show if the account exists.
    res.json({ data: {} });
    afterReply(() => sendLink(email));
  },
});
