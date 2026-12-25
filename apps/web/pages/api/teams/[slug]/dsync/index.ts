import { api } from '@/lib/api';
import { createDirectory, listDirectories } from '@/lib/directories';
import env from '@/lib/env';
import { directorySchema, validateWithSchema } from '@/lib/zod';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

export default api(
  {
    GET: async (req, res) => {
      const member = await throwIfNoTeamAccess(req, res);
      throwIfNotAllowed(member, 'team_dsync', 'read');
      res.json({ data: await listDirectories(member.teamId) });
    },

    POST: async (req, res) => {
      const member = await throwIfNoTeamAccess(req, res);
      throwIfNotAllowed(member, 'team_dsync', 'create');
      const values = validateWithSchema(directorySchema, req.body);
      res
        .status(201)
        .json({ data: await createDirectory(member.teamId, values) });
    },
  },
  { enabled: () => env.teamFeatures.dsync }
);
