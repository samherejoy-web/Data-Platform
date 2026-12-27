/** The data of the control pages: one customer, the suppression, the markets and the jobs. */

export type CustomerDetail = {
  account: {
    account_id: string;
    status: 'pending' | 'approved' | 'suspended';
    plan: string;
    daily_export_limit: number | null;
  };
  credits: { total: number; held: number; available: number };
  used_30_days: number;
  last_use: string | null;
  exports: {
    id: string;
    entity: string;
    format: string;
    status: string;
    outcome: string | null;
    fault: string | null;
    total: number;
    created_at: string;
  }[];
  /** Null: this role does not see payments. */
  payments:
    | {
        id: string;
        item: string;
        amount: number;
        reversed: number;
        currency: string;
        paid_at: string;
      }[]
    | null;
};

export type OpenView = { id: string; account_id: string; ends_at: string };

export type OverviewData = {
  money: {
    revenue: { currency: string; amount: number; payments: number }[];
  } | null;
  customers: {
    active: number;
    credits_used: number;
    suspended: number;
    exports_open: number;
    exports_complete: number;
    exports_stopped: number;
  } | null;
  system: {
    jobs_waiting: number;
    jobs_failed: number;
    oldest_job_seconds: number;
    index_queue: number;
    email_checks_today: number;
    email_checks_stopped_until: string | null;
    searches: { count: number; failed: number; p95_ms: number | null };
  } | null;
};

export type Entry = {
  id: number;
  kind: 'email' | 'phone' | 'linkedin';
  source: string;
  reason: string;
  created_by: string;
  created_at: string;
  reversed: boolean;
};

export type Reversal = {
  id: number;
  entry_id: number;
  reason: string;
  status: string;
  requested_by: string;
  created_at: string;
  apply_after: string | null;
};

export type Gate = {
  country: string;
  field_class: 'all' | 'email' | 'phone';
  plans: string[] | null;
};
export type Gates = { open: Gate[]; refused_buyers: string[] };
export type GateVersion = {
  id: number;
  gates: Gates;
  created_by: string;
  reason: string;
  created_at: string;
};

export type JobRow = {
  id: number;
  kind: string;
  target: string | null;
  status: 'queued' | 'running' | 'done' | 'failed';
  attempt: number;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  restarted_as: number | null;
  can_restart: boolean;
};

export type Paged<Row> = { rows: Row[]; next_before: number | null };

export type FileAnswer = {
  added: number;
  already: number;
  refused: number;
  refused_lines: number[];
};

/** The proxy accepts 2 MB and waits 8 seconds, so a long file goes in parts. */
export const MAX_PART_LINES = 10_000;
export const MAX_PART_BYTES = 1_000_000;

export type Part = { first: number; lines: string[] };

/** The parts of a list, with the number of the lines before each part. */
export const partsOf = (text: string): Part[] => {
  const encoder = new TextEncoder();
  const parts: Part[] = [];
  let bytes = 0;
  text
    .replace(/^\uFEFF/, '')
    .split(/\r\n|\r|\n/)
    .forEach((line, index) => {
      const size = encoder.encode(line).length + 1;
      const last = parts[parts.length - 1];
      if (
        !last ||
        last.lines.length >= MAX_PART_LINES ||
        bytes + size > MAX_PART_BYTES
      ) {
        parts.push({ first: index, lines: [line] });
        bytes = size;
      } else {
        last.lines.push(line);
        bytes += size;
      }
    });
  return parts;
};

/** One answer for all parts. The line numbers are those of the full file. */
export const sumOf = (
  answers: { first: number; answer: FileAnswer }[]
): FileAnswer =>
  answers.reduce<FileAnswer>(
    (sum, { first, answer }) => ({
      added: sum.added + answer.added,
      already: sum.already + answer.already,
      refused: sum.refused + answer.refused,
      refused_lines: [
        ...sum.refused_lines,
        ...answer.refused_lines.map((line) => line + first),
      ].slice(0, 100),
    }),
    { added: 0, already: 0, refused: 0, refused_lines: [] }
  );

const regions = new Intl.DisplayNames('en', { type: 'region' });

/** The name of a country code, or the text itself if it is no code. */
export const countryName = (code: string) => {
  try {
    return regions.of(code) ?? code;
  } catch {
    return code;
  }
};

const nameOfGate = ({ country, field_class, plans }: Gate) =>
  `${countryName(country)} (${
    { all: 'emails and phones', email: 'emails', phone: 'phones' }[field_class]
  }, ${plans ? plans.join(', ') : 'all plans'})`;

/** What a change of the markets does, as sentences for the confirmation. */
export const changesOfGates = (before: Gates, after: Gates) => {
  const [old, now] = [before, after].map(({ open }) => open.map(nameOfGate));
  const missing = (from: string[], list: string[]) =>
    from.filter((item) => !list.includes(item));
  return [
    ...missing(now, old).map((name) => `Opens ${name}`),
    ...missing(old, now).map((name) => `Closes ${name}`),
    ...missing(after.refused_buyers, before.refused_buyers).map(
      (code) => `Refuses buyers in ${countryName(code)}`
    ),
    ...missing(before.refused_buyers, after.refused_buyers).map(
      (code) => `Accepts buyers in ${countryName(code)}`
    ),
  ];
};
