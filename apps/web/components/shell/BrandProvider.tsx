import {
  type CSSProperties,
  type ReactNode,
  createContext,
  useContext,
  useMemo,
  useState,
} from 'react';

export type Brand = {
  name: string;
  logoUrl: string | null;
  faviconUrl: string | null;
  accent: string;
  accentInk: string;
  supportEmail: string | null;
  termsUrl: string | null;
  privacyUrl: string | null;
};

export const defaultBrand: Brand = {
  name: 'ProofLead',
  logoUrl: null,
  faviconUrl: null,
  accent: '#ff8d6b',
  accentInk: '#331005',
  supportEmail: null,
  termsUrl: null,
  privacyUrl: null,
};

const INK = '#f5eeea';
// The --lc token. Its contrast is 3 or more on each surface.
const CONTROL_EDGE = '#8c7b71';
// --p2 is the lightest surface, so the contrast there is the lowest.
const LIGHTEST_SURFACE = '#2b2320';
const COLOR = /^#[0-9a-f]{6}$/;
export const ASSET_KEY = /^[0-9a-f]{64}\.(png|jpg|webp|svg)$/;
const EMAIL =
  /^[A-Za-z0-9._%+-]{1,64}@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/;
// Visible ASCII without quotes, backslash, angle brackets and similar characters.
const URL_TEXT = /^[!#-;=?-[\]-_a-~]{1,500}$/;
// eslint-disable-next-line no-control-regex
const CONTROL = /[\x00-\x1f\x7f-\x9f\u2028\u2029]/;

const luminance = (color: string) =>
  [1, 3, 5]
    .map((start) => parseInt(color.slice(start, start + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
    .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);

/** The WCAG contrast of two colours of the form #rrggbb. */
export const contrast = (a: string, b: string) => {
  const [dark, light] = [luminance(a), luminance(b)].sort((x, y) => x - y);
  return (light + 0.05) / (dark + 0.05);
};

/**
 * Moves the accent away from the colour of its text, to white or to black.
 * So the contrast on hover is never lower than the contrast that checkBrand accepts.
 */
const hoverOf = ({ accent, accentInk }: Brand) => {
  const target = luminance(accent) > luminance(accentInk) ? 255 : 0;
  const parts = [1, 3, 5].map((start) => {
    const part = parseInt(accent.slice(start, start + 2), 16);
    return Math.round(part + (target - part) * 0.12);
  });
  return `#${parts.map((part) => part.toString(16).padStart(2, '0')).join('')}`;
};

const matching = (pattern: RegExp, value: unknown) =>
  typeof value === 'string' && pattern.test(value) ? value : null;

const color = (value: unknown) =>
  matching(COLOR, typeof value === 'string' ? value.toLowerCase() : value);

const httpsUrl = (value: unknown) => {
  const text = matching(URL_TEXT, value);
  if (!text?.startsWith('https://') || !URL.canParse(text)) return null;
  const { username, password } = new URL(text);
  return username || password ? null : text;
};

// Visitors read the files of a published brand here.
const PUBLIC_ASSETS = '/api/brand/assets';

const assetUrl = (value: unknown, assets: string) => {
  const key = matching(ASSET_KEY, value);
  return key && `${assets}/${key}`;
};

/**
 * Reads the answer of GET /v1/brand/public. The core service checks these values too.
 * A bad value gets the ProofLead default, so a page can always use the result.
 */
export const checkBrand = (value: unknown, assets = PUBLIC_ASSETS): Brand => {
  if (typeof value !== 'object' || value === null) return defaultBrand;
  const raw = value as Record<string, unknown>;
  const name =
    typeof raw.product_name === 'string' ? raw.product_name.trim() : '';
  const accent = color(raw.accent);
  const accentInk = color(raw.accent_ink);
  // The two colours are one pair. One good colour with a default colour can be hard to read.
  const goodPair = accent && accentInk && contrast(accent, accentInk) >= 4.5;
  return {
    name:
      name && name.length <= 80 && !CONTROL.test(name)
        ? name
        : defaultBrand.name,
    logoUrl: assetUrl(raw.logo_dark_key, assets),
    faviconUrl: assetUrl(raw.favicon_key, assets),
    accent: goodPair ? accent : defaultBrand.accent,
    accentInk: goodPair ? accentInk : defaultBrand.accentInk,
    supportEmail: matching(EMAIL, raw.support_email),
    termsUrl: httpsUrl(raw.terms_url),
    privacyUrl: httpsUrl(raw.privacy_url),
  };
};

const BrandContext = createContext<Brand>(defaultBrand);
const LayerContext = createContext<HTMLElement | null>(null);

export const useBrand = () => useContext(BrandContext);

/** The element for dialogs, menus and tooltips. It is inside the provider, so it has the brand. */
export const useLayer = () => useContext(LayerContext);

/** Gives the brand to all components below it. `brand` is the raw answer of the core service. */
export const BrandProvider = ({
  brand: raw,
  assets,
  children,
}: {
  brand?: unknown;
  /** The address of the files, without the key. A draft has a different one. */
  assets?: string;
  children: ReactNode;
}) => {
  const brand = useMemo(() => checkBrand(raw, assets), [raw, assets]);
  const [layer, setLayer] = useState<HTMLElement | null>(null);
  const onSurface = contrast(brand.accent, LIGHTEST_SURFACE);
  const style = {
    '--ac': brand.accent,
    '--on': brand.accentInk,
    '--ach': hoverOf(brand),
    '--ace': onSurface >= 3 ? brand.accent : CONTROL_EDGE,
    '--act': onSurface >= 4.5 ? brand.accent : INK,
  } as CSSProperties;

  return (
    <BrandContext.Provider value={brand}>
      <LayerContext.Provider value={layer}>
        <div className="ui-root" style={style}>
          {children}
          <div ref={setLayer} />
        </div>
      </LayerContext.Provider>
    </BrandContext.Provider>
  );
};
