import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  BrandProvider,
  checkBrand,
  contrast,
  defaultBrand,
  useBrand,
} from '@/components/shell/BrandProvider';

const key = `${'a1'.repeat(32)}.svg`;
const good = {
  product_name: 'Northline',
  logo_dark_key: key,
  logo_light_key: null,
  favicon_key: key,
  accent: '#86DCD3',
  accent_ink: '#05302c',
  support_email: 'help@northline.example',
  terms_url: 'https://northline.example/terms',
  privacy_url: 'https://northline.example/privacy?a=1',
};

describe('checkBrand', () => {
  it.each([undefined, null, 'text', 7, [], {}])(
    'gives the ProofLead brand for %p',
    (value) => expect(checkBrand(value)).toEqual(defaultBrand)
  );

  it('accepts a good brand', () => {
    expect(checkBrand(good)).toEqual({
      name: 'Northline',
      logoUrl: `/api/brand/assets/${key}`,
      faviconUrl: `/api/brand/assets/${key}`,
      accent: '#86dcd3',
      accentInk: '#05302c',
      supportEmail: 'help@northline.example',
      termsUrl: 'https://northline.example/terms',
      privacyUrl: 'https://northline.example/privacy?a=1',
    });
  });

  it.each([
    'red',
    '#fff',
    '#12345g',
    '#86dcd3;background:url(https://bad.example)',
    '#86dcd3\n',
    '</style><script>alert(1)</script>',
    'var(--no)',
    0x86dcd3,
    ['#86dcd3'],
  ])('refuses the bad colour %p and keeps the default pair', (accent) => {
    const brand = checkBrand({ ...good, accent });
    expect(brand.accent).toBe('#ff8d6b');
    expect(brand.accentInk).toBe('#331005');
    expect(checkBrand({ ...good, accent_ink: accent }).accent).toBe('#ff8d6b');
    expect(brand.name).toBe('Northline');
  });

  it('refuses two colours that are hard to read together', () => {
    const brand = checkBrand({ ...good, accent_ink: '#86dcd0' });
    expect([brand.accent, brand.accentInk]).toEqual(['#ff8d6b', '#331005']);
  });

  it.each([
    'http://northline.example',
    'javascript:alert(1)',
    'data:text/html,x',
    '//northline.example',
    '/terms',
    'https://user:pass@northline.example',
    'https://northline.example/"onclick="x',
    'https://northline.example/\nx',
    '',
    5,
  ])('refuses the link %p', (link) => {
    const brand = checkBrand({ ...good, terms_url: link, privacy_url: link });
    expect([brand.termsUrl, brand.privacyUrl]).toEqual([null, null]);
  });

  it.each([
    '../../secret.png',
    'https://bad.example/logo.png',
    `${'a1'.repeat(32)}.html`,
    `${'A1'.repeat(32)}.svg`,
    `${key}?x=1`,
    `${key}\n`,
    12,
  ])('refuses the asset key %p', (asset) => {
    const brand = checkBrand({
      ...good,
      logo_dark_key: asset,
      favicon_key: asset,
    });
    expect([brand.logoUrl, brand.faviconUrl]).toEqual([null, null]);
  });

  it.each(['', '   ', 'a\nb', 'x'.repeat(81), 3])(
    'refuses the name %p',
    (product_name) =>
      expect(checkBrand({ ...good, product_name }).name).toBe('ProofLead')
  );

  it.each(['help', 'a@b', 'a@b.example?bcc=x@y.example', 'a b@c.example'])(
    'refuses the support address %p',
    (support_email) =>
      expect(checkBrand({ ...good, support_email }).supportEmail).toBeNull()
  );
});

describe('BrandProvider', () => {
  const Name = () => createElement('b', null, useBrand().name);
  const render = (brand?: unknown) =>
    renderToStaticMarkup(
      createElement(BrandProvider, { brand } as any, createElement(Name))
    );

  it('puts the checked colours in the page of the server', () => {
    const html = render(good);
    expect(html).toContain('--ac:#86dcd3;--on:#05302c');
    expect(html).toContain('<b>Northline</b>');
  });

  it('never puts a bad colour in the page', () => {
    const html = render({ ...good, accent: 'red;}</style><script>x' });
    expect(html).toContain('--ac:#ff8d6b;--on:#331005');
    expect(html).not.toContain('script');
  });

  it('uses the text colour for focus when the accent is too dark', () => {
    const dark = { ...good, accent: '#331005', accent_ink: '#ffffff' };
    expect(render(dark)).toContain('--act:#f5eeea');
    expect(render(good)).toContain('--act:#86dcd3');
  });

  const token = (html: string, name: string) =>
    new RegExp(`--${name}:(#[0-9a-f]{6})`).exec(html)?.[1] ?? 'missing';

  it.each([
    ['#181311', '#8c7b71'],
    ['#1d4ed8', '#8c7b71'],
    ['#dc2626', '#dc2626'],
  ])('gives a button with the accent %s the edge %s', (accent, edge) => {
    const html = render({ ...good, accent, accent_ink: '#ffffff' });
    expect(token(html, 'ac')).toBe(accent);
    expect(token(html, 'ace')).toBe(edge);
  });

  it('keeps the contrast of the text on hover for each accepted accent', () => {
    let count = 0;
    for (let i = 0; i < 4096; i++) {
      const accent = `#${[i >> 8, (i >> 4) & 15, i & 15]
        .map((part) => (part * 17).toString(16).padStart(2, '0'))
        .join('')}`;
      for (const accent_ink of ['#ffffff', '#000000', '#331005']) {
        if (contrast(accent, accent_ink) < 4.5) continue;
        count++;
        const hover = token(render({ ...good, accent, accent_ink }), 'ach');
        if (!(contrast(hover, accent_ink) >= contrast(accent, accent_ink)))
          throw new Error(`${accent} ${accent_ink} ${hover}`);
      }
    }
    expect(count).toBeGreaterThan(1000);
  });

  it('gives the ProofLead brand without a provider', () => {
    expect(renderToStaticMarkup(createElement(Name))).toBe('<b>ProofLead</b>');
  });
});
