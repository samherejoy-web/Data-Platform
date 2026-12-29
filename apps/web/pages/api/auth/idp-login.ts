import { api } from '@/lib/api';
import { isAuthProviderEnabled } from '@/lib/auth';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { limit } from '@/lib/limits';
import { startSession } from '@/lib/session';
import { acceptTeamSignIn } from '@/lib/sso/accept';
import { readProfile } from '@/lib/sso/profile';
import { makeTicket, readTicket } from '@/lib/sso/ticket';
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
      const body = validateWithSchema(idpLoginSchema, req.body);
      await limit(req, res, 'sso');
      if ('ticket' in body) {
        const userId = readTicket(body.ticket);
        if (!userId || !(await startSession(req, res, userId))) {
          throw new ApiError(401, 'This sign-in is not valid.');
        }
        res.json({ data: {} });
        return;
      }
      const profile = await profileOf(body.code);
      const user = profile && (await acceptTeamSignIn(profile));
      if (!user) {
        throw new ApiError(401, 'This sign-in is not valid.');
      }
      // A stranger can send a link with their own code. So the person must agree to the account
      // first, and the present session stays until then.
      res.json({ data: { email: user.email, ticket: makeTicket(user.id) } });
    },
  },
  { enabled: () => isAuthProviderEnabled('idp-initiated') }
);
