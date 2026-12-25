import { type Brand, checkBrand } from '@/components/shell/BrandProvider';

const TIMEOUT_MS = 2000;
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

let cached: { until: number; brand: Promise<RawBrand> } | undefined;

/**
 * The published brand, for BrandProvider. It is null if the core service does not answer, and
 * then BrandProvider uses the ProofLead default.
 */
export const publicBrand = () => {
  if (!cached || cached.until <= Date.now()) {
    cached = { until: Date.now() + CACHE_MS, brand: load() };
  }
  return cached.brand;
};

/** The checked brand, for emails. */
export const currentBrand = async (): Promise<Brand> =>
  checkBrand(await publicBrand());

/** Null means that the file is not public or does not exist. */
export const brandAsset = async (key: string) => {
  const response = await askCore(`/assets/${key}`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('The core service has a fault');
  return Buffer.from(await response.arrayBuffer());
};
