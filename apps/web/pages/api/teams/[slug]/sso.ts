import type { NextApiRequest, NextApiResponse } from 'next';
import { api } from '@/lib/api';
import env from '@/lib/env';
import type { Action } from '@/lib/permissions';
import {
  clientIdSchema,
  createConnection,
  deleteConnection,
  getOwnConnection,
  listConnections,
  updateConnection,
} from '@/lib/sso/connections';
import { validateWithSchema } from '@/lib/zod';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

// The team always comes from the membership, never from the request.
const teamFor = async (
  req: NextApiRequest,
  res: NextApiResponse,
  action: Action
) => {
  const member = await throwIfNoTeamAccess(req, res);
  throwIfNotAllowed(member, 'team_sso', action);
  return member.teamId;
};

export default api(
  {
    GET: async (req, res) => {
      const teamId = await teamFor(req, res, 'read');
      if (!('clientID' in req.query)) {
        res.json(await listConnections(teamId));
        return;
      }
      const { clientID } = validateWithSchema(clientIdSchema, req.query);
      res.json([await getOwnConnection(teamId, clientID)]);
    },

    POST: async (req, res) => {
      const teamId = await teamFor(req, res, 'create');
      res.status(201).json(await createConnection(teamId, req.body));
    },

    PATCH: async (req, res) => {
      const teamId = await teamFor(req, res, 'update');
      await updateConnection(teamId, req.body);
      res.status(204).end();
    },

    DELETE: async (req, res) => {
      const teamId = await teamFor(req, res, 'delete');
      const { clientID } = validateWithSchema(clientIdSchema, req.query);
      await deleteConnection(teamId, clientID);
      res.status(204).end();
    },
  },
  { enabled: () => env.teamFeatures.sso }
);
