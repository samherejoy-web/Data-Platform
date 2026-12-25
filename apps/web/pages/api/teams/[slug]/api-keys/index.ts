import { api } from '@/lib/api';
import env from '@/lib/env';
import { createApiKeySchema, validateWithSchema } from '@/lib/zod';
import { createApiKey, fetchApiKeys } from 'models/apiKey';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

export default api(
  {
    GET: async (req, res) => {
      const member = await throwIfNoTeamAccess(req, res);
      throwIfNotAllowed(member, 'team_api_key', 'read');
      res.json({ data: await fetchApiKeys(member.teamId) });
    },

    POST: async (req, res) => {
      const member = await throwIfNoTeamAccess(req, res);
      throwIfNotAllowed(member, 'team_api_key', 'create');
      const { name } = validateWithSchema(createApiKeySchema, req.body);
      const apiKey = await createApiKey({ name, teamId: member.teamId });
      res.status(201).json({ data: { apiKey } });
    },
  },
  { enabled: () => env.teamFeatures.apiKey }
);
