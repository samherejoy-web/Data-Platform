/** The decision about an assistant that asks for access, from the browser. */
import { send } from '@/lib/admin/request';
import type { Scope } from '@/lib/apiKeys';

export type ConnectRequest = {
  /** The assistant wrote this name, so it can be false. */
  name: string;
  address: string;
  this_computer: boolean;
  scopes: Scope[];
};
export type ConnectTeam = { id: string; name: string; isOwner: boolean };
type Decided = { url: string };

const path = (request: string, action: string) =>
  `/api/core/v1/connections/requests/${encodeURIComponent(request)}/${action}`;

export const allowRequest = (
  request: string,
  team: string,
  body: { scopes: Scope[]; daily_credits: number | null }
): Promise<Decided> =>
  send(path(request, 'allow'), {
    method: 'POST',
    headers: { 'x-account-id': team, 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });

export const refuseRequest = (request: string): Promise<Decided> =>
  send(path(request, 'refuse'), { method: 'POST' });
