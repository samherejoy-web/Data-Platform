import type { NextApiRequest, NextApiResponse } from 'next';
import { throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';
import { api } from './api';
import env from './env';
import type { Action } from './permissions';

// The payment routes do not exist when payments are off.
export const paymentsApi = (methods: Parameters<typeof api>[0]) =>
  api(methods, { enabled: () => env.teamFeatures.payments });

export const requirePayer = async (
  req: NextApiRequest,
  res: NextApiResponse,
  action: Action
) => {
  const member = await throwIfNoTeamAccess(req, res);
  throwIfNotAllowed(member, 'team_payments', action);
  return member;
};
