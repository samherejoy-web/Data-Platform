import type { NextApiRequest, NextApiResponse } from 'next';
import { api } from '@/lib/api';
import {
  deleteDirectory,
  getOwnDirectory,
  updateDirectory,
} from '@/lib/directories';
import env from '@/lib/env';
import type { Action } from '@/lib/permissions';
import { updateDirectorySchema, validateWithSchema } from '@/lib/zod';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

// The directory always comes from the URL, never from the body.
const directoryFor = async (
  req: NextApiRequest,
  res: NextApiResponse,
  action: Action
) => {
  const member = await throwIfNoTeamAccess(req, res);
  throwIfNotAllowed(member, 'team_dsync', action);
  return getOwnDirectory(member.teamId, String(req.query.directoryId));
};

export default api(
  {
    GET: async (req, res) => {
      res.json({ data: await directoryFor(req, res, 'read') });
    },

    PATCH: async (req, res) => {
      const { id } = await directoryFor(req, res, 'update');
      const values = validateWithSchema(updateDirectorySchema, req.body);
      res.json({ data: await updateDirectory(id, values) });
    },

    DELETE: async (req, res) => {
      const { id } = await directoryFor(req, res, 'delete');
      res.json({ data: await deleteDirectory(id) });
    },
  },
  { enabled: () => env.teamFeatures.dsync }
);
