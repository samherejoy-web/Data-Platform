/** The plans and the packs on the staff page. */
import type { Catalog, Price } from '@/lib/money/api';
import { showNumber } from './format';

export type PlanVersion = {
  id: number;
  starts_at: string;
  catalog: Catalog;
  created_by: string;
  reason: string;
};

/** The version that customers have now. The list has the newest version first. */
export const activePlans = (versions: PlanVersion[], now = Date.now()) =>
  versions
    .filter(({ starts_at }) => Date.parse(starts_at) <= now)
    .sort(
      (a, b) =>
        Date.parse(b.starts_at) - Date.parse(a.starts_at) || b.id - a.id
    )[0];

/** One plan or one pack as text fields. A pack has no year price. */
export type ItemForm = {
  /** Only for the page. */
  id: number;
  key: string;
  isNew: boolean;
  name: string;
  credits: string;
  monthInr: string;
  monthUsd: string;
  yearInr: string;
  yearUsd: string;
  forSale: boolean;
};

export type CatalogForm = { plans: ItemForm[]; packs: ItemForm[] };

const amount = (value: number) => (value / 100).toFixed(value % 100 ? 2 : 0);

let nextId = 0;
export const newItem = (): ItemForm => ({
  id: ++nextId,
  key: '',
  isNew: true,
  name: '',
  credits: '',
  monthInr: '',
  monthUsd: '',
  yearInr: '',
  yearUsd: '',
  forSale: true,
});

export const formOfCatalog = ({ plans, packs }: Catalog): CatalogForm => ({
  plans: plans.map((plan) => ({
    ...newItem(),
    isNew: false,
    key: plan.key,
    name: plan.name,
    credits: `${plan.monthly_credits}`,
    monthInr: amount(plan.month.inr),
    monthUsd: amount(plan.month.usd),
    yearInr: amount(plan.year.inr),
    yearUsd: amount(plan.year.usd),
    forSale: plan.for_sale,
  })),
  packs: packs.map((pack) => ({
    ...newItem(),
    isNew: false,
    key: pack.key,
    name: pack.name,
    credits: `${pack.credits}`,
    monthInr: amount(pack.price.inr),
    monthUsd: amount(pack.price.usd),
  })),
});

const MOST = 1_000_000_000;

/** The catalog of the form, or the errors by `id.field`. */
export const catalogOf = (
  form: CatalogForm
): { catalog: Catalog; errors: Record<string, string> } => {
  const errors: Record<string, string> = {};
  const whole = (item: ItemForm, field: 'credits') => {
    const text = item[field].trim();
    if (/^\d+$/.test(text) && Number(text) <= MOST) return Number(text);
    errors[`${item.id}.${field}`] = 'Write a whole number.';
    return 0;
  };
  const money = (
    item: ItemForm,
    field: 'monthInr' | 'monthUsd' | 'yearInr' | 'yearUsd',
    free: boolean
  ) => {
    const text = item[field].trim();
    const [units, cents = ''] = text.split('.');
    // Without decimals in the calculation, 19.99 stays 1999.
    const value = /^\d+(\.\d{1,2})?$/.test(text)
      ? Number(units) * 100 + Number(cents.padEnd(2, '0'))
      : NaN;
    if (value <= MOST && (free ? value === 0 : value > 0)) return value;
    errors[`${item.id}.${field}`] = free
      ? 'The free plan costs 0.'
      : 'Write a price above 0, for example 49 or 49.50.';
    return 0;
  };
  const names = (item: ItemForm, others: ItemForm[]) => {
    const key = item.key.trim();
    const name = item.name.trim();
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(key))
      errors[`${item.id}.key`] = 'Use small letters, numbers and underscores.';
    else if (others.some((one) => one !== item && one.key.trim() === key))
      errors[`${item.id}.key`] = 'This key is in the list.';
    if (!name) errors[`${item.id}.name`] = 'Write a name.';
    return { key, name };
  };
  const catalog = {
    plans: form.plans.map((item, index) => {
      const free = index === 0;
      return {
        ...names(item, form.plans),
        monthly_credits: whole(item, 'credits'),
        month: {
          inr: money(item, 'monthInr', free),
          usd: money(item, 'monthUsd', free),
        },
        year: {
          inr: money(item, 'yearInr', free),
          usd: money(item, 'yearUsd', free),
        },
        for_sale: item.forSale,
      };
    }),
    packs: form.packs.map((item) => {
      const credits = whole(item, 'credits');
      if (!credits)
        errors[`${item.id}.credits`] ??= 'Write a whole number above 0.';
      return {
        ...names(item, form.packs),
        credits,
        price: {
          inr: money(item, 'monthInr', false),
          usd: money(item, 'monthUsd', false),
        },
      };
    }),
  };
  return { catalog, errors };
};

const price = ({ inr, usd }: Price) => `₹${amount(inr)} / $${amount(usd)}`;

const factsOf = (catalog: Catalog) =>
  new Map([
    ...catalog.plans.map(
      (plan): [string, Record<string, string>] => [
        `plan ${plan.key}`,
        {
          name: plan.name,
          credits: showNumber(plan.monthly_credits),
          'price for a month': price(plan.month),
          'price for a year': price(plan.year),
          'for sale': plan.for_sale ? 'yes' : 'no',
        },
      ]
    ),
    ...catalog.packs.map((pack): [string, Record<string, string>] => [
      `pack ${pack.key}`,
      {
        name: pack.name,
        credits: showNumber(pack.credits),
        price: price(pack.price),
      },
    ]),
  ]);

/** The differences as one line for each change. */
export const changesOfCatalogs = (old: Catalog | null, now: Catalog) => {
  const before = factsOf(old ?? { plans: [], packs: [] });
  const after = factsOf(now);
  const lines: string[] = [];
  after.forEach((facts, item) => {
    const past = before.get(item);
    if (!past) lines.push(`New ${item}: ${Object.values(facts).join(', ')}`);
    else
      for (const [name, value] of Object.entries(facts))
        if (past[name] !== value)
          lines.push(`${item}, ${name}: ${past[name]} → ${value}`);
  });
  before.forEach((_, item) => {
    if (!after.has(item)) lines.push(`Removed ${item}`);
  });
  const order = ({ plans }: Catalog) => plans.map(({ key }) => key).join(', ');
  if (old && !lines.length && order(old) !== order(now))
    lines.push(`Order: ${order(now)}`);
  return lines;
};
