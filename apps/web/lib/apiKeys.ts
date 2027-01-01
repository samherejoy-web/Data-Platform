/** The keys of the public API of one team, from the browser. */
import { send } from '@/lib/admin/request';

export const SCOPES = ['search', 'reveal', 'export'] as const;
export type Scope = (typeof SCOPES)[number];
export type ApiKey = {
  id: string;
  name: string;
  start: string;
  /** True for an assistant that signed in. It has no key. */
  connection: boolean;
  scopes: Scope[];
  /** Null: the key cannot spend credits. */
  daily_credits: number | null;
  daily_records: number;
  ends_at: string | null;
  created_at: string;
  last_used_at: string | null;
  /** The last time that the key had an address that it did not use before. */
  new_address_at: string | null;
  suspended_at: string | null;
};
export type NewKey = {
  name: string;
  scopes: Scope[];
  daily_credits: number | null;
  days: number | null;
};
export type Call = {
  id: number;
  action: string;
  at: string;
  records: number;
  credits: number;
  status: number | null;
  new_address: boolean;
};

const call = <T>(
  team: string,
  path: string,
  method = 'GET',
  body?: unknown
): Promise<T> =>
  send(`/api/core/v1/api-keys${path}`, {
    method,
    headers: {
      'x-account-id': team,
      ...(body !== undefined && { 'content-type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const listKeys = (team: string) => call<ApiKey[]>(team, '');
export const makeKey = (team: string, body: NewKey) =>
  call<ApiKey & { token: string }>(team, '', 'POST', body);
export const removeKey = (team: string, id: string) =>
  call<undefined>(team, `/${id}`, 'DELETE');
export const resumeKey = (team: string, id: string) =>
  call<ApiKey>(team, `/${id}/resume`, 'POST');
export const limitKey = (
  team: string,
  id: string,
  daily_credits: number | null
) => call<ApiKey>(team, `/${id}/limit`, 'PUT', { daily_credits });
export const listCalls = (team: string, id: string) =>
  call<Call[]>(team, `/${id}/calls`);
