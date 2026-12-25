import { afterReply, api } from '@/lib/api';
import { sendPasswordResetEmail } from '@/lib/email/sendPasswordResetEmail';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { validateRecaptcha } from '@/lib/recaptcha';
import { generateToken } from '@/lib/server-common';
import { forgotPasswordSchema, validateWithSchema } from '@/lib/zod';
import { getUser } from 'models/user';

const sendLink = async (email: string) => {
  const user = await getUser({ email });
  if (!user) return;
  const token = generateToken();
  await prisma.passwordReset.create({
    data: { email, token, expiresAt: new Date(Date.now() + 60 * 60 * 1000) },
  });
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
