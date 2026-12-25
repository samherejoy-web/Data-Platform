import { showNumber } from './format';

const MAX = 100_000;

/** The amounts of a rate card, in the order of the page. */
export const rates = [
  { name: 'email_record', label: 'Email record', unit: 'credits' },
  { name: 'mobile_phone', label: 'Mobile phone', unit: 'credits' },
  { name: 'other_phone', label: 'Other phone', unit: 'credits' },
  {
    name: 'companies_per_credit',
    label: 'Companies for one credit',
    unit: 'companies',
    min: 1,
  },
  { name: 'repeat_free_months', label: 'Same record is free', unit: 'months' },
  { name: 'bounce_days', label: 'Time to report a bounce', unit: 'days' },
  { name: 'free_plan_credits', label: 'Free plan', unit: 'credits' },
  {
    name: 'approval_over_records',
    label: 'First export without approval',
    unit: 'records',
  },
  { name: 'daily_export_limit', label: 'Daily export limit', unit: 'records' },
  { name: 'rollover_months', label: 'Unused credits stay', unit: 'months' },
  { name: 'pack_expiry_months', label: 'Credit packs last', unit: 'months' },
  { name: 'grace_days', label: 'Grace after a failed payment', unit: 'days' },
];

const rateOf = (name: string) => rates.find((rate) => rate.name === name);
const labelOf = (name: string) => rateOf(name)?.label ?? name;

export type RateCard = {
  plans: Record<string, Record<string, number>>;
} & { [name: string]: unknown };

export type RateVersion = {
  id: number;
  starts_at: string;
  created_at: string;
  created_by: string;
  reason: string;
  card: RateCard;
};

/** One amount that is different for one plan. The ID is only for the page. */
export type Exception = {
  id: number;
  plan: string;
  rate: string;
  amount: string;
};

export type RateForm = {
  amounts: Record<string, string>;
  exceptions: Exception[];
};

export const formOf = (card: RateCard): RateForm => ({
  amounts: Object.fromEntries(
    rates.map(({ name }) => [name, String(card[name])])
  ),
  exceptions: Object.entries(card.plans)
    .flatMap(([plan, values]) =>
      Object.entries(values).map(([rate, amount]) => ({
        plan,
        rate,
        amount: String(amount),
      }))
    )
    .map((exception, id) => ({ id, ...exception })),
});

const checkAmount = (name: string, text: string) => {
  const min = rateOf(name)?.min ?? 0;
  const amount = /^\d{1,6}$/.test(text.trim()) ? Number(text) : NaN;
  return amount >= min && amount <= MAX
    ? { amount }
    : {
        error: `Write a whole number from ${min} to ${showNumber(MAX)}.`,
      };
};

/** The card, or the errors. The name of an error is the rate, or ID.plan or ID.amount. */
export const cardOf = ({ amounts, exceptions }: RateForm) => {
  const errors: Record<string, string> = {};
  const card: RateCard = { plans: {} };
  for (const { name } of rates) {
    const { amount, error } = checkAmount(name, amounts[name]);
    if (error) errors[name] = error;
    else card[name] = amount;
  }
  for (const { id, plan, rate, amount: text } of exceptions) {
    const { amount, error } = checkAmount(rate, text);
    if (error) errors[`${id}.amount`] = error;
    if (!/^[a-z][a-z0-9_-]{0,39}$/.test(plan)) {
      errors[`${id}.plan`] =
        'Use small letters, numbers, - and _. Start with a letter.';
    } else if (card.plans[plan]?.[rate] !== undefined) {
      errors[`${id}.plan`] = 'This plan has this exception already.';
    } else {
      (card.plans[plan] ??= {})[rate] = amount ?? 0;
    }
  }
  return { card: Object.keys(errors).length ? null : card, errors };
};

const amountsOf = (card: RateCard) =>
  Object.fromEntries([
    ...rates.map(({ name, label }) => [label, card[name]]),
    ...Object.entries(card.plans).flatMap(([plan, values]) =>
      Object.entries(values).map(([rate, amount]) => [
        `${plan}, ${labelOf(rate)}`,
        amount,
      ])
    ),
  ]) as Record<string, number | undefined>;

const showAmount = (amount?: number) =>
  amount === undefined ? 'no exception' : showNumber(amount);

/** What the new card changes, as short texts. */
export const changesOfCards = (old: RateCard | null, card: RateCard) => {
  if (!old) return [];
  const [before, after] = [amountsOf(old), amountsOf(card)];
  return Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))
    .filter((name) => before[name] !== after[name])
    .map(
      (name) =>
        `${name}: ${showAmount(before[name])} → ${showAmount(after[name])}`
    );
};

export type VersionState = 'later' | 'active' | 'past';

// The clock of the browser can be behind. No version is made after the time of the database.
const presentTime = (versions: RateVersion[], now: number) =>
  Math.max(now, ...versions.map(({ created_at }) => Date.parse(created_at)));

/** `versions` has the last start time first, as the core service gives it. */
export const stateOfVersions = (versions: RateVersion[], now = Date.now()) => {
  const time = presentTime(versions, now);
  const active = versions.findIndex(
    ({ starts_at }) => Date.parse(starts_at) <= time
  );
  return Object.fromEntries(
    versions.map(({ id }, i) => [
      id,
      i === active ? 'active' : active === -1 || i < active ? 'later' : 'past',
    ])
  ) as Record<number, VersionState>;
};

export const activeOf = (versions: RateVersion[]) => {
  const states = stateOfVersions(versions);
  return versions.find(({ id }) => states[id] === 'active');
};

/**
 * What a new version does. A version has all rates, so it also sets back a change that starts
 * before it. `before` is the version that it replaces, and `next` is the one that replaces it.
 */
export const planOf = (
  versions: RateVersion[],
  card: RateCard,
  startsAt: string | null,
  now = Date.now()
) => {
  const start = startsAt ? Date.parse(startsAt) : presentTime(versions, now);
  const isBefore = ({ starts_at }: RateVersion) =>
    Date.parse(starts_at) <= start;
  const before = versions.find(isBefore);
  const later = versions.filter((version) => !isBefore(version));
  return {
    before,
    changes: changesOfCards(before?.card ?? null, card),
    next: later[later.length - 1] as RateVersion | undefined,
  };
};
