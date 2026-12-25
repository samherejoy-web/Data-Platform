import { type Brand, checkBrand } from '@/components/shell/BrandProvider';

const TIMEOUT_MS = 2000;
// A visitor waits only this long.
const WAIT_MS = 500;
const CACHE_MS = 5000;

// What a visitor can see. See PublicBrand in the core service.
const PUBLIC_FIELDS = [
  'product_name',
  'logo_dark_key',
  'logo_light_key',
  'favicon_key',
  'accent',
  'accent_ink',
  'support_email',
  'terms_url',
  'privacy_url',
];

// Asks the public part of the core service. No token and no cookie goes with it.
const askCore = (path: string) =>
  fetch(`${process.env.PL_CORE_URL}/v1/brand/public${path}`, {
    cache: 'no-store',
    redirect: 'error',
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });

export type RawBrand = Record<string, unknown> | null;

const load = async (): Promise<RawBrand> => {
  try {
    const response = await askCore('');
    const value = response.ok ? await response.json() : null;
    return (
      value &&
      Object.fromEntries(
        PUBLIC_FIELDS.filter((name) => name in value).map((name) => [
          name,
          value[name],
        ])
      )
    );
  } catch {
    return null;
  }
};

type State = {
  /** The last good brand. A failure never replaces it. */
  good: RawBrand;
  /** The next question to the core service is after this time. */
  until: number;
  /** The question that has no answer yet, with a limit for the time that a visitor waits. */
  running?: Promise<unknown>;
};

// One state for the server, also when Next.js loads this module more than one time.
const shared = global as { brandState?: State };
const state = () => (shared.brandState ??= { good: null, until: 0 });

/** For tests. */
export const forgetBrand = () => {
  shared.brandState = undefined;
};

/** Starts a new question if the time of the last answer is over. Ends after a short time. */
const refresh = async () => {
  const current = state();
  if (!current.running && current.until <= Date.now()) {
    const work = load().then((brand) => {
      current.good = brand ?? current.good;
      current.until = Date.now() + CACHE_MS;
      current.running = undefined;
    });
    current.running = Promise.race([
      work,
      new Promise((resolve) => setTimeout(resolve, WAIT_MS)),
    ]);
  }
  await current.running;
};

/**
 * The published brand, for BrandProvider. If the server has a brand, this does not wait. It is null
 * if there was never a good answer, and then BrandProvider uses the ProofLead default.
 */
export const publicBrand = async () => {
  const running = refresh();
  if (!state().good) await running;
  return state().good;
};

/** The same, but it waits a short time for a new answer. */
export const latestBrand = async () => {
  await refresh();
  return state().good;
};

/** The checked brand, for emails. An email cannot change later, so it waits for a new answer. */
export const currentBrand = async (): Promise<Brand> =>
  checkBrand(await latestBrand());

/** Null means that the file is not public or does not exist. */
export const brandAsset = async (key: string) => {
  const response = await askCore(`/assets/${key}`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('The core service has a fault');
  return Buffer.from(await response.arrayBuffer());
};
