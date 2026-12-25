import { api } from '@/lib/api';
import { domainOf } from '@/lib/email/utils';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { listConnections } from '@/lib/sso/connections';
import { emailSchema, validateWithSchema } from '@/lib/zod';

// Finds the team for a sign-in with SSO. It uses only the domain of the email, so the answer
// does not show if the account exists.
export default api(
  {
    POST: async (req, res) => {
      const { email } = validateWithSchema(emailSchema, req.body);
      await limit(req, res, 'sso', email);

      const row = await prisma.teamDomain.findUnique({
        where: { domain: domainOf(email) ?? '' },
      });
      const connections = row ? await listConnections(row.teamId) : [];
      if (!row || connections.every(({ deactivated }) => deactivated)) {
        throw new ApiError(
          404,
          'Single sign-on is not available for this email.',
          'no_sso'
        );
      }
      res.json({ data: { teamId: row.teamId } });
    },
  },
  { enabled: () => env.teamFeatures.sso }
);
