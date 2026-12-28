/** The search requests of one team, from the browser. */
import { send } from '@/lib/admin/request';
import type { Entity, Filters, SearchField, Sort } from './state';

export type SearchRow = {
  id: string;
  company_id: string | null;
  values: Record<string, unknown>;
  matched: string[];
};

export type SearchResult = {
  rows: SearchRow[];
  total: number;
  exact: boolean;
  cursor: string;
};

export type ValueCount = { value: string; count: number; exact: boolean };

export type View = {
  id: string;
  name: string;
  filters: Record<string, unknown>;
  columns: string[];
  version: number;
};

const call = <T>(
  teamId: string,
  path: string,
  method = 'GET',
  body?: unknown
): Promise<T> =>
  send(`/api/core/v1${path}`, {
    method,
    headers: {
      'x-account-id': teamId,
      ...(body !== undefined && { 'content-type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const listFields = (team: string, entity: Entity) =>
  call<SearchField[]>(team, `/search/${entity}/fields`);

export const findRows = (
  team: string,
  entity: Entity,
  body: {
    filters: Filters;
    columns: string[];
    sort: Sort[];
    size: number;
    page: number;
    cursor: string | null;
  }
) => call<SearchResult>(team, `/search/${entity}`, 'POST', body);

export const countAll = (team: string, entity: Entity, filters: Filters) =>
  call<{ total: number }>(team, `/search/${entity}/total`, 'POST', { filters });

export const countValues = async (
  team: string,
  entity: Entity,
  filters: Filters,
  field: string,
  starts_with: string
) => {
  const fields = [{ field, starts_with }];
  const answer = await call<Record<string, ValueCount[]>>(
    team,
    `/search/${entity}/counts`,
    'POST',
    { filters, fields }
  );
  return answer[field] ?? [];
};

export const readSentence = (team: string, entity: Entity, sentence: string) =>
  call<{ filters: Filters; rest: string[] }>(
    team,
    `/search/${entity}/sentence`,
    'POST',
    { sentence }
  );

export const listViews = (team: string) => call<View[]>(team, '/views');

export const createView = (team: string, view: Omit<View, 'id' | 'version'>) =>
  call<View>(team, '/views', 'POST', view);

export const updateView = (
  team: string,
  { id, version }: View,
  changes: Partial<View>
) => call<View>(team, `/views/${id}`, 'PATCH', { ...changes, version });

export const deleteView = (team: string, id: string) =>
  call<undefined>(team, `/views/${id}`, 'DELETE');
