export type BrandValues = {
  product_name: string;
  logo_dark_key: string | null;
  logo_light_key: string | null;
  favicon_key: string | null;
  accent: string;
  accent_ink: string;
  support_email: string | null;
  sender_name: string | null;
  sender_email: string | null;
  terms_url: string | null;
  privacy_url: string | null;
  custom_domain: string | null;
};

export type BrandRow = BrandValues & {
  id: string;
  status: string;
  version: number;
  published_at: string | null;
};

export type BrandOverview = {
  published: BrandRow;
  draft: BrandRow | null;
  archived: BrandRow[];
};

/** The values that staff can change, without the ID, the status and the times. */
export const valuesOf = (brand: BrandRow): BrandValues => ({
  product_name: brand.product_name,
  logo_dark_key: brand.logo_dark_key,
  logo_light_key: brand.logo_light_key,
  favicon_key: brand.favicon_key,
  accent: brand.accent,
  accent_ink: brand.accent_ink,
  support_email: brand.support_email,
  sender_name: brand.sender_name,
  sender_email: brand.sender_email,
  terms_url: brand.terms_url,
  privacy_url: brand.privacy_url,
  custom_domain: brand.custom_domain,
});
