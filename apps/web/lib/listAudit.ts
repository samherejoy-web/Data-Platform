/** The list audits of one team, from the browser. */
import { send } from '@/lib/admin/request';

export type AuditStatus = 'reading' | 'mapping' | 'running' | 'done' | 'failed';
export type AuditItem = {
  id: string;
  status: AuditStatus;
  created_at: string;
  expires_at: string;
};
export type AuditColumn = {
  position: number;
  header: string;
  fill_rate: number;
  suggested: string | null;
  choices: string[];
};
export type Share = { percent: number; low: number; high: number };
type SmallCount = { count: number | null; under_five: boolean };
export type Report = {
  rows: number;
  unreadable_rows: number;
  closed_rows: number;
  emails: Record<
    | 'given'
    | 'missing'
    | 'bad_form'
    | 'filler'
    | 'duplicates'
    | 'role'
    | 'free'
    | 'disposable'
    | 'no_mail_server'
    | 'server_unknown',
    number
  >;
  phones: Record<'given' | 'bad_form' | 'damaged', number>;
  sample: {
    population: number;
    asked: number;
    answered: number;
    estimate: Record<
      'deliverable' | 'risky' | 'undeliverable' | 'unknown',
      Share
    > | null;
    reason: string | null;
  };
  replacements: {
    compared: number;
    companies: SmallCount;
    replaceable: SmallCount;
  } | null;
};
export type Audit = AuditItem & {
  progress: number;
  message: string | null;
  columns: AuditColumn[];
  report: Report | null;
};

export const MAX_LIST_BYTES = 5 * 1024 * 1024;
export const LIST_FILES = ['csv', 'xlsx'];

const call = <T>(
  team: string,
  path: string,
  method = 'GET',
  body?: unknown
): Promise<T> =>
  send(`/api/core/v1/list-audits${path}`, {
    method,
    headers: {
      'x-account-id': team,
      ...(body !== undefined && { 'content-type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const listAudits = (team: string) => call<AuditItem[]>(team, '');
export const readAudit = (team: string, id: string) =>
  call<Audit>(team, `/${id}`);
export const deleteAudit = (team: string, id: string) =>
  call<undefined>(team, `/${id}`, 'DELETE');
export const startAudit = (
  team: string,
  id: string,
  body: { columns: { position: number; key: string }[]; country: string | null }
) => call<{ id: string }>(team, `/${id}/start`, 'POST', body);

export const sendAudit = (team: string, file: File): Promise<{ id: string }> =>
  send(`/api/core/v1/list-audits?name=${encodeURIComponent(file.name)}`, {
    method: 'POST',
    headers: {
      'x-account-id': team,
      'content-type': 'application/octet-stream',
    },
    body: file,
  });

export const isWorking = ({ status }: AuditItem) =>
  status === 'reading' || status === 'running';
