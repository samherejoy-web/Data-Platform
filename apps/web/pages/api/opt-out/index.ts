import { api } from '@/lib/api';
import { askOptOut } from '@/lib/core/opt-out';
import { sendOptOutEmail } from '@/lib/email/sendOptOutEmail';
import { limit } from '@/lib/limits';
import { validateRecaptcha } from '@/lib/recaptcha';
import { forgotPasswordSchema, validateWithSchema } from '@/lib/zod';

// Each address gets the same mail and the same answer, so nobody learns if we have the person.
// The answer waits for the mail. If the mail fails, the person must know it.
export default api({
  POST: async (req, res) => {
    const { email, recaptchaToken } = validateWithSchema(
      forgotPasswordSchema,
      req.body
    );
    await limit(req, res, 'optOut', email);
    await validateRecaptcha(recaptchaToken);
    await sendOptOutEmail(email, await askOptOut(email));
    res.json({ data: {} });
  },
});
