/** The import of files: types, texts, the upload, and the changes of a mapping. */
import { RequestError, core, uploadPart } from './request';

export type Counts = {
  read: number;
  created: number;
  merged: number;
  rejected: number;
  quarantined: number;
  /** The rows with a person that has no country. An old import does not have it. */
  no_market?: number;
};

export type Status =
  | 'uploading'
  | 'profiling'
  | 'mapping'
  | 'dry_run'
  | 'ready'
  | 'running'
  | 'done'
  | 'failed'
  | 'undoing'
  | 'undone';

export type Batch = {
  id: string;
  filename: string;
  size_bytes: number;
  table_name: string | null;
  source_name: string;
  source_class: string;
  source_date: string | null;
  priority: number;
  status: Status;
  dry_counts: Counts | null;
  counts: Counts | null;
  error_code: string | null;
  version: number;
  created_by: string;
  created_at: string;
  finished_at: string | null;
};

export type SourceColumn = {
  position: number;
  header: string;
  fill_rate: number;
  distinct: number;
  examples: string[];
  suggested: string | null;
  score: number;
  choices: string[];
};

export type TargetField = {
  key: string;
  label: string;
  entity: 'person' | 'company';
  type: string;
};

export type Action =
  | 'map'
  | 'ignore'
  | 'split_name'
  | 'join'
  | 'constant'
  | 'undecided';
export type Transform =
  | 'none'
  | 'date_dmy'
  | 'date_mdy'
  | 'country_default'
  | 'lookup';

export type MapItem = {
  position: number | null;
  action: Action;
  key: string | null;
  transform: Transform;
  argument: string | Record<string, string> | null;
  order: number;
};

export type BatchDetail = Batch & {
  columns: SourceColumn[];
  fields: TargetField[];
  mapping: MapItem[];
  /** The key is the position of a column, the key of a constant, or "identity". */
  problems: Record<string, string>;
  dry_run_current: boolean;
};

export type Reject = { row_number: number; kind: string; reason: string };

type Tone = 'neutral' | 'success' | 'warning' | 'danger';

export const statusOf: Record<Status, { text: string; tone: Tone }> = {
  uploading: { text: 'Upload', tone: 'neutral' },
  profiling: { text: 'Reads the file', tone: 'neutral' },
  mapping: { text: 'Needs a mapping', tone: 'warning' },
  dry_run: { text: 'Dry run', tone: 'neutral' },
  ready: { text: 'Ready to start', tone: 'warning' },
  running: { text: 'Import runs', tone: 'neutral' },
  done: { text: 'Complete', tone: 'success' },
  failed: { text: 'Failed', tone: 'danger' },
  undoing: { text: 'Undo runs', tone: 'neutral' },
  undone: { text: 'Undone', tone: 'neutral' },
};

/** After these faults, the same step can start again. */
export const canContinue = ({ status, error_code }: Batch) =>
  status === 'failed' &&
  (error_code === 'internal_error' || error_code === 'no_space');

/** The server works now, so the page asks again after a short time. */
export const isWorking = (status?: Status) =>
  status === 'profiling' ||
  status === 'dry_run' ||
  status === 'running' ||
  status === 'undoing';

export const sourceClasses = [
  ['not_classified', 'Not classified'],
  ['manual_research', 'Manual research'],
  ['public_business_source', 'Public business source'],
  ['licensed_partner', 'Licensed partner'],
] as const;

const reasons: Record<string, string> = {
  // The file
  empty: 'The file has no rows.',
  unreadable: 'The server cannot read this file. Save it as CSV and try again.',
  unsafe_archive: 'The zip file is not safe to open.',
  too_large: 'The file is too large. Save it as CSV, or divide it.',
  too_many_columns: 'The file has more than 500 columns.',
  no_space: 'The server does not have sufficient disk space.',
  access_file: 'Use the connector to export an Access file first.',
  no_header:
    'The first row has the values of a person. Add a row with the names of the columns.',
  undo_failed: 'The undo stopped before its end. Start the undo again.',
  parts_missing: 'Some parts of the file are missing. Upload the file again.',
  internal_error: 'The import stopped because of a fault in the server.',
  // A row
  cell_count: 'The row has more cells than the header.',
  cell_too_long: 'A cell is too long.',
  row_too_long: 'The row is too long.',
  open_quote: 'A quotation mark does not close.',
  bad_text: 'The row has characters that are not readable.',
  no_identity: 'The row has no name with a company, email or LinkedIn URL.',
  junk: 'The row has only test values or empty words.',
};

export const reasonOf = (code: string) => reasons[code] ?? code;

export const showSize = (bytes: number) => {
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toFixed(unit && value < 10 ? 1 : 0)} ${units[unit]}`;
};

const ATTEMPTS = 6;
const TOGETHER = 3;

/** A fault that can go away: no network, a busy server, or too many requests. */
const canRepeat = (error: unknown) =>
  error instanceof RequestError &&
  (error.status === 0 || error.status === 429 || error.status >= 500);

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Does the work again after a fault that can go away. */
const repeat = async <T>(
  work: () => Promise<T>,
  pause: number,
  canStop: () => boolean
): Promise<T> => {
  for (let attempt = 1; ; attempt++) {
    try {
      return await work();
    } catch (error) {
      if (canStop() || attempt === ATTEMPTS || !canRepeat(error)) throw error;
      const { retryAfter } = error as RequestError;
      await wait(Math.max(pause * 2 ** (attempt - 1), retryAfter * 1000));
      if (canStop()) throw error;
    }
  }
};

/** Ends the upload. The server can accept this and its answer can still be lost. */
const endUpload = async (id: string) => {
  try {
    await core(`/imports/${id}/complete`, 'POST');
  } catch (error) {
    if (!(error instanceof RequestError) || error.code !== 'wrong_status')
      throw error;
    const { status } = await core<Batch>(`/imports/${id}`);
    if (status === 'uploading') throw error;
  }
};

/**
 * Sends the file in parts. A part that fails goes again, and the other parts stay. `sent` gets the
 * numbers of the parts that arrived. With the same `sent`, a second call sends only the others.
 */
export const uploadFile = async (
  file: Blob,
  { id, part_bytes }: { id: string; part_bytes: number },
  onProgress: (share: number) => void,
  {
    pause = 1000,
    sent = new Set<number>(),
    signal,
  }: { pause?: number; sent?: Set<number>; signal?: AbortSignal } = {}
) => {
  const count = Math.ceil(file.size / part_bytes);
  const missing = Array.from({ length: count }, (_, i) => i + 1).filter(
    (number) => !sent.has(number)
  );
  let failed = false;
  const canStop = () => failed || !!signal?.aborted;
  const work = async () => {
    while (missing.length && !canStop()) {
      const number = missing.shift() as number;
      const part = file.slice((number - 1) * part_bytes, number * part_bytes);
      try {
        await repeat(
          () => uploadPart(`/imports/${id}/parts/${number}`, part, signal),
          pause,
          canStop
        );
      } catch (error) {
        failed = true;
        throw error;
      }
      sent.add(number);
      // After a fault, a part that was on its way can still arrive.
      if (!canStop()) onProgress(sent.size / count);
    }
  };
  onProgress(sent.size / count);
  await Promise.all(Array.from({ length: TOGETHER }, work));
  signal?.throwIfAborted();
  try {
    await repeat(() => endUpload(id), pause, canStop);
  } catch (error) {
    if (error instanceof RequestError && error.code === 'parts_missing')
      sent.clear();
    throw error;
  }
};

/** One item for each column, also for a column that the saved mapping does not name. */
export const itemsOf = ({
  columns,
  mapping,
}: Pick<BatchDetail, 'columns' | 'mapping'>): MapItem[] => [
  ...columns.map(
    ({ position }) =>
      mapping.find((item) => item.position === position) ??
      newItem(position, 'ignore')
  ),
  ...mapping.filter(({ position }) => position === null),
];

export const newItem = (position: number | null, action: Action): MapItem => ({
  position,
  action,
  key: null,
  transform: 'none',
  argument: null,
  order: position ?? 0,
});

/** A different action or field removes the options that have no meaning now. */
export const changeItem = (
  item: MapItem,
  change: Partial<MapItem>,
  fields: TargetField[]
): MapItem => {
  const next = { ...item, ...change };
  if (next.action !== 'map' && next.action !== 'join') {
    return {
      ...newItem(next.position, next.action),
      ...(next.action === 'constant' && {
        key: next.key,
        argument: next.argument,
      }),
    };
  }
  // The argument of a join is the text between the values, so the join has no transform.
  if (next.action === 'join') {
    next.transform = 'none';
    if (item.action !== 'join') next.argument = null;
  } else {
    const allowed = transformsOf(fields.find(({ key }) => key === next.key));
    if (!allowed.some(([name]) => name === next.transform))
      next.transform = 'none';
    if (next.transform !== item.transform || item.action !== 'map')
      next.argument = change.argument ?? null;
  }
  return next;
};

export const transformsOf = (field?: TargetField): [Transform, string][] => [
  ['none', 'Keep the value'],
  ...(field?.type === 'date'
    ? ([
        ['date_dmy', 'Date: day first'],
        ['date_mdy', 'Date: month first'],
      ] as [Transform, string][])
    : []),
  ...(field?.key === 'country' || field?.key === 'company_country'
    ? ([['country_default', 'Fill empty cells']] as [Transform, string][])
    : []),
  ['lookup', 'Replace values'],
];

/** The text form of a lookup has one pair in each line: old = new */
export const lookupText = (argument: MapItem['argument']) =>
  argument && typeof argument === 'object'
    ? Object.entries(argument)
        .map(([old, now]) => `${old} = ${now}`)
        .join('\n')
    : '';

export const lookupOf = (text: string) =>
  Object.fromEntries(
    text
      .split('\n')
      .filter((line) => line.includes('='))
      .map((line) => {
        const [old, ...rest] = line.split('=');
        return [old.trim(), rest.join('=').trim()];
      })
      .filter(([old]) => old)
  );
