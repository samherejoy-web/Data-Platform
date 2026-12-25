const NOTHING = '–';

const time = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
  timeZone: 'UTC',
});

/** All times are in UTC, so two persons in different countries see the same text. */
export const showTime = (value: string) =>
  `${time.format(new Date(value))} UTC`;

export const showNumber = (value: number) => value.toLocaleString('en-US');

const DAY_MS = 24 * 60 * 60 * 1000;
const startOf = (day: string, add = 0) =>
  new Date(Date.parse(`${day}T00:00:00Z`) + add)
    .toISOString()
    .replace('.000Z', 'Z');

/** The filter of the audit list. The end is not part of it there, so this gives the next day. */
export const dayRange = (first: string, last: string) => ({
  ...(first && { from: startOf(first) }),
  ...(last && { to: startOf(last, DAY_MS) }),
});

export type Change = { name: string; before: string; after: string };

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** One entry for each single value. A list is one value. */
const flat = (value: unknown, name = ''): [string, unknown][] =>
  isObject(value)
    ? Object.entries(value).flatMap(([key, part]) =>
        flat(part, name ? `${name}.${key}` : key)
      )
    : name
      ? [[name, value]]
      : [];

const show = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return NOTHING;
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  if (Array.isArray(value)) return value.map(show).join(', ') || NOTHING;
  return isObject(value) ? JSON.stringify(value) : String(value);
};

/** The values that are different in the two states of one audit row. */
export const changesOf = (before: unknown, after: unknown): Change[] => {
  const old = Object.fromEntries(flat(before));
  const now = Object.fromEntries(flat(after));
  return Array.from(new Set([...Object.keys(old), ...Object.keys(now)]))
    .map((name) => ({
      name,
      before: show(old[name]),
      after: show(now[name]),
    }))
    .filter((change) => change.before !== change.after);
};

/** The address of a link, or null. Only http and https are safe. */
export const safeHref = (value: unknown) => {
  if (typeof value !== 'string' || !URL.canParse(value)) return null;
  const { protocol, href } = new URL(value);
  return protocol === 'https:' || protocol === 'http:' ? href : null;
};
