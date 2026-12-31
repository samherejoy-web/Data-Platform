/** Reveal, exports, credits and payments of one team, from the browser. */
import { RequestError, send } from '@/lib/admin/request';
import type { Entity, Filters, Sort } from '@/lib/search/state';

const headers = (team: string, json: boolean) => ({
  'x-account-id': team,
  ...(json && { 'content-type': 'application/json' }),
});

const call = <T>(
  team: string,
  path: string,
  method = 'GET',
  body?: unknown
): Promise<T> =>
  send(`/api/core/v1${path}`, {
    method,
    headers: headers(team, body !== undefined),
    body: body === undefined ? undefined : JSON.stringify(body),
  });

/** One key for one intention. A second try with the same key pays nothing two times. */
export const newKey = () => crypto.randomUUID();

export type Credits = {
  total: number;
  held: number;
  available: number;
  next_expiry: string | null;
  limit: number | null;
  used: number;
};

export const creditsPath = (team: string) => ['credits', team] as const;
export const readCredits = (team: string) => call<Credits>(team, '/credits');

export type LedgerRow = {
  id: number;
  kind: 'grant' | 'charge' | 'give_back' | 'expire' | 'adjust';
  source: string | null;
  credits: number;
  balance_after: number;
  ends_at: string | null;
  created_at: string;
};

export const readLedger = (team: string, before?: number) =>
  call<{ rows: LedgerRow[]; next_before: number | null }>(
    team,
    `/credits/ledger?limit=25${before ? `&before=${before}` : ''}`
  );

export type Contact = {
  value: string;
  status: string | null;
  catch_all: boolean | null;
  extension: string | null;
  line_type: string | null;
  do_not_call: boolean | null;
};

export type RevealRow = {
  id: string;
  requested_ids: string[];
  credits: number;
  contacts: Record<string, Contact>;
};

export type RevealBody = {
  entity: Entity;
  ids: string[];
  fields: string[];
  allow_unknown: boolean;
};

export const priceReveal = (team: string, body: RevealBody) =>
  call<{ rows: RevealRow[]; credits: number }>(team, '/price', 'POST', body);

export const reveal = (
  team: string,
  body: RevealBody & { key: string; max_credits: number }
) =>
  call<{ rows: RevealRow[]; charged: number; balance: number }>(
    team,
    '/reveal',
    'POST',
    body
  );

export type ExportStatus =
  | 'running'
  | 'waiting'
  | 'finishing'
  | 'complete'
  | 'cancelled'
  | 'stopped';

export type Export = {
  id: string;
  entity: Entity;
  format: string;
  status: ExportStatus;
  fault: string | null;
  total: number;
  delivered: number;
  left_out: Record<string, number>;
  charged: number;
  max_credits: number;
  created_at: string;
  wake_at: string | null;
  file_until: string | null;
};

export type ExportBody = {
  entity: Entity;
  ids?: string[];
  filters?: Filters;
  sort?: Sort[];
  count?: number;
  columns: string[];
  allow_unknown: boolean;
};

export const priceExport = (team: string, body: ExportBody) =>
  call<{ records: number; max_credits: number; available: number }>(
    team,
    '/exports/price',
    'POST',
    body
  );

export const createExport = (
  team: string,
  body: ExportBody & { key: string; format: string; max_credits: number }
) => call<Export>(team, '/exports', 'POST', body);

export const listExports = (team: string, before?: string) =>
  call<Export[]>(team, `/exports?rows=25${before ? `&before=${before}` : ''}`);

export const cancelExport = (team: string, id: string) =>
  call<Export>(team, `/exports/${id}/cancel`, 'POST');

export type Receipt = {
  id: string;
  ordered_at: string;
  finished_at: string;
  records: number;
  delivered: number;
  credits: number;
  left_out: Record<string, number>;
  columns: { key: string; label: string }[];
  file: { format: string; bytes: number; sha256: string } | null;
};

export const readReceipt = (team: string, id: string) =>
  call<Receipt>(team, `/exports/${id}/receipt`);

export const isOpen = ({ status }: Export) =>
  ['running', 'waiting', 'finishing'].includes(status);

/** Gives a file to the browser. A link cannot do this, because the request needs the team. */
const save = (data: Blob, name: string) => {
  const url = URL.createObjectURL(data);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  // The browser reads the address after the click.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
};

export const saveExport = async (team: string, id: string) => {
  const url = `/api/core/v1/exports/${id}/file`;
  const response = await fetch(url, { headers: headers(team, false) });
  if (!response.ok) {
    const answer = await response.json().catch(() => null);
    const { code = 'unknown', message } = answer?.error ?? {};
    throw new RequestError(
      response.status,
      code,
      message ?? 'The file did not load. Try again.'
    );
  }
  const name = /filename="([^"]+)"/.exec(
    response.headers.get('content-disposition') ?? ''
  );
  save(await response.blob(), name?.[1] ?? `export-${id}`);
};

export const saveReceipt = (receipt: Receipt) =>
  save(
    new Blob([JSON.stringify(receipt, null, 2)], { type: 'application/json' }),
    `receipt-${receipt.id}.json`
  );

export type Price = { inr: number; usd: number };
export type Plan = {
  key: string;
  name: string;
  monthly_credits: number;
  month: Price;
  year: Price;
  for_sale: boolean;
};
export type Pack = { key: string; name: string; credits: number; price: Price };
export type Catalog = { plans: Plan[]; packs: Pack[] };

export const readPlans = (team: string) => call<Catalog>(team, '/plans');

export type Payments = {
  country: string | null;
  currency: string | null;
  /** The highest plan that the customer paid for, or free. */
  plan: string;
  /** The plan that the team can use now. Staff can give it without a payment. */
  current_plan: string;
  plans: {
    plan: string;
    period: 'month' | 'year';
    amount: number;
    currency: string;
    status: 'active' | 'ending' | 'past_due';
    renews: boolean;
    paid_until: string;
  }[];
  payments: {
    id: string;
    kind: string;
    item: string;
    period: string | null;
    amount: number;
    currency: string;
    status: 'paid' | 'partly_returned' | 'returned';
    paid_at: string;
  }[];
};

export const readPayments = (team: string) => call<Payments>(team, '/payments');

export const cancelPlan = (team: string) =>
  call<Payments>(team, '/payments/cancel', 'POST');

export type Checkout = {
  order: string;
  provider: 'stripe' | 'razorpay';
  url: string | null;
  key_id: string | null;
  order_ref: string | null;
  subscription_ref: string | null;
};

/** The pay page is a new document, so the order goes there in the storage of this tab. */
const PAY_KEY = 'prooflead.pay';

export type PayOrder = {
  key_id: string;
  order_ref: string | null;
  subscription_ref: string | null;
};

export const keepOrder = (order: PayOrder) =>
  sessionStorage.setItem(PAY_KEY, JSON.stringify(order));

export const takeOrder = (): PayOrder | null => {
  const text = sessionStorage.getItem(PAY_KEY);
  // A reload must not open an old order one more time.
  sessionStorage.removeItem(PAY_KEY);
  try {
    return text ? JSON.parse(text) : null;
  } catch {
    return null;
  }
};

export type Limit = { user_id: string; credits: number | null };

export const readLimits = (team: string) =>
  call<Limit[]>(team, '/credits/limits');

export const saveLimit = (team: string, user: string, credits: number | null) =>
  call<Limit>(team, `/credits/limits/${encodeURIComponent(user)}`, 'PUT', {
    credits,
  });

export const BOUNCE_FILES = ['csv', 'tsv', 'txt', 'xlsx', 'eml'];
export const MAX_BOUNCE_BYTES = 2 * 1024 * 1024;

export const sendBounces = (
  team: string,
  type: string,
  file: File
): Promise<{ id: string }> =>
  send(`/api/core/v1/bounces?type=${type}`, {
    method: 'POST',
    headers: {
      ...headers(team, false),
      'content-type': 'application/octet-stream',
    },
    body: file,
  });

type BounceCount = {
  count: number;
  reasons: { reason: string; message: string; count: number }[];
};

export type BounceReport = {
  id: string;
  status: 'processing' | 'done' | 'failed';
  message: string | null;
  credits: number;
  accepted: BounceCount;
  refused: BounceCount;
  waiting: BounceCount;
};

export const readBounces = (team: string, id: string) =>
  call<BounceReport>(team, `/bounces/${id}`);

export const startCheckout = (
  team: string,
  body: {
    plan?: string;
    pack?: string;
    period?: 'month' | 'year';
    country?: string;
    return_path: string;
    key: string;
  }
) => call<Checkout>(team, '/payments/checkout', 'POST', body);

export const saveCountry = (team: string, country: string) =>
  call<Payments>(team, '/billing-country', 'PUT', { country });

/** An amount in the smallest unit, as text. */
export const showMoney = (amount: number, currency: string, language = 'en') =>
  new Intl.NumberFormat(language, {
    style: 'currency',
    currency: currency.toUpperCase(),
    minimumFractionDigits: amount % 100 ? 2 : 0,
  }).format(amount / 100);
