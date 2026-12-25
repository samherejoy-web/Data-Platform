import { api } from '@/lib/api';
import { isAuthProviderEnabled, verifyPassword } from '@/lib/auth';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { clearLoginLimit, limit, passwordWork } from '@/lib/limits';
import { validateRecaptcha } from '@/lib/recaptcha';
import { startSession } from '@/lib/session';
import { loginSchema, validateWithSchema } from '@/lib/zod';
import { getUser } from 'models/user';

const wrongPassword = () =>
  new ApiError(
    401,
    'The email or the password is not correct.',
    'invalid_credentials'
  );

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
      const correct = await passwordWork(req, 'login', email, (address) =>
        verifyPassword(password, user?.password, address)
      );
      if (!user?.password || !correct) {
        throw wrongPassword();
      }
      if (env.confirmEmail && !user.emailVerified) {
        throw new ApiError(
          403,
          'Confirm your email before you continue.',
          'confirm_your_email'
        );
      }

      if (!(await startSession(req, res, user.id, user.password))) {
        throw wrongPassword();
      }
      await clearLoginLimit(req, email);
      res.json({ data: {} });
    },
  },
  { enabled: () => isAuthProviderEnabled('credentials') }
);
