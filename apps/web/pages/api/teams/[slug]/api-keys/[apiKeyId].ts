import { api } from '@/lib/api';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { deleteApiKeySchema, validateWithSchema } from '@/lib/zod';
import { deleteApiKey } from 'models/apiKey';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

export default api(
  {
    DELETE: async (req, res) => {
      const member = await throwIfNoTeamAccess(req, res);
      throwIfNotAllowed(member, 'team_api_key', 'delete');
      const { apiKeyId } = validateWithSchema(deleteApiKeySchema, req.query);
      if (!(await deleteApiKey(apiKeyId, member.teamId)).count) {
        throw new ApiError(404, 'Not found.');
      }
      res.status(204).end();
    },
  },
  { enabled: () => env.teamFeatures.apiKey }
);
