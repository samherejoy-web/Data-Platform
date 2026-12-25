import { api } from '@/lib/api';
import { isAuthProviderEnabled } from '@/lib/auth';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { limit } from '@/lib/limits';
import { startSession } from '@/lib/session';
import { acceptTeamSignIn } from '@/lib/sso/accept';
import { readProfile } from '@/lib/sso/profile';
import { idpLoginSchema, validateWithSchema } from '@/lib/zod';

// Reads the profile for the code that the SSO library put in the address of the page.
const profileOf = async (code: string) => {
  const { oauthController } = await jackson();
  try {
    const { access_token } = await oauthController.token({
      grant_type: 'authorization_code',
      client_id: 'dummy',
      client_secret: 'dummy',
      redirect_uri: env.appUrl,
      code,
    });
    return await readProfile(access_token);
  } catch (error) {
    console.error('sso sign-in fault', (error as Error)?.name);
    return null;
  }
};

export default api(
  {
    POST: async (req, res) => {
      const { code } = validateWithSchema(idpLoginSchema, req.body);
      await limit(req, res, 'sso');
      const profile = await profileOf(code);
      const user = profile && (await acceptTeamSignIn(profile));
      if (!user) {
        throw new ApiError(401, 'This sign-in is not valid.');
      }
      await startSession(req, res, user.id);
      res.json({ data: {} });
    },
  },
  { enabled: () => isAuthProviderEnabled('idp-initiated') }
);
