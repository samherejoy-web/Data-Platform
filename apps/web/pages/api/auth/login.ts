import { api } from '@/lib/api';
import { isAuthProviderEnabled, verifyPassword } from '@/lib/auth';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { clearLoginLimit, limit } from '@/lib/limits';
import { validateRecaptcha } from '@/lib/recaptcha';
import { startSession } from '@/lib/session';
import { loginSchema, validateWithSchema } from '@/lib/zod';
import { getUser } from 'models/user';

// The hash of a random text that nobody knows. A check of it takes the same time as a real check,
// so the time of the answer does not show if the account exists.
const NO_PASSWORD =
  '$2b$12$wicBUh2Dmy9wqchPsNPweOHxlwmFOmDQ54RpFgb5lKwkF9ML3fzAm';

export default api(
  {
    POST: async (req, res) => {
      const { email, password, recaptchaToken } = validateWithSchema(
        loginSchema,
        req.body
      );
      await limit(req, res, 'login', email);
      await validateRecaptcha(recaptchaToken);

      const user = await getUser({ email });
      const correct = await verifyPassword(
        password,
        user?.password ?? NO_PASSWORD
      );
      if (!user?.password || !correct) {
        throw new ApiError(
          401,
          'The email or the password is not correct.',
          'invalid_credentials'
        );
      }
      if (env.confirmEmail && !user.emailVerified) {
        throw new ApiError(
          403,
          'Confirm your email before you continue.',
          'confirm_your_email'
        );
      }

      await clearLoginLimit(req, email);
      await startSession(req, res, user.id);
      res.json({ data: {} });
    },
  },
  { enabled: () => isAuthProviderEnabled('credentials') }
);
