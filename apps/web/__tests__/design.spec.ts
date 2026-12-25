import { readFileSync } from 'node:fs';
import { contrast } from '@/components/shell/BrandProvider';
import { getServerSideProps } from 'pages/design-preview';

const css = readFileSync('styles/tokens.css', 'utf8');
const token = (name: string) => {
  const value = new RegExp(`--${name}: (#[0-9a-f]{6});`).exec(css)?.[1];
  if (!value) throw new Error(`No token ${name}`);
  return value;
};
const surfaces = ['bg', 'p1', 'p2'];

it('keeps the tokens below .ui-root', () => {
  expect(css).not.toMatch(/^:root \{/m);
  const page = /:root:has\(\.ui-root\) \{\s*background: (#\w+);/.exec(css);
  expect(page?.[1]).toBe(token('bg'));
});

it('keeps the approved colours', () => {
  const names = ['bg', 'p1', 'p2', 'ln', 'ink', 'mut', 'no', 'ac', 'on'];
  expect(names.map(token)).toEqual([
    '#181311',
    '#201a17',
    '#2b2320',
    '#3b312c',
    '#f5eeea',
    '#b5a79f',
    '#f3a6c4',
    '#ff8d6b',
    '#331005',
  ]);
});

it.each(['ink', 'mut', 'no', 'ok', 'warn', 'act'])(
  'gives the text colour %s a contrast of 4.5 on each surface',
  (name) => {
    for (const surface of surfaces)
      expect(contrast(token(name), token(surface))).toBeGreaterThanOrEqual(4.5);
  }
);

it('gives the edge of a control a contrast of 3 on each surface', () => {
  for (const surface of surfaces)
    expect(contrast(token('lc'), token(surface))).toBeGreaterThanOrEqual(3);
});

it.each([
  ['on', 'ac'],
  ['on-no', 'no'],
])('gives the text %s on %s a contrast of 4.5', (text, fill) =>
  expect(contrast(token(text), token(fill))).toBeGreaterThanOrEqual(4.5)
);

describe('the design preview page', () => {
  const env = { ...process.env };
  afterEach(() => {
    process.env = { ...env };
  });

  it.each([
    ['production', undefined, false],
    ['production', '0', false],
    ['production', 'true', false],
    ['production', '1', true],
    ['development', undefined, true],
  ])('in %s with DESIGN_PREVIEW=%s: shown %s', (mode, flag, shown) => {
    process.env = { ...env, NODE_ENV: mode, DESIGN_PREVIEW: flag } as any;
    if (flag === undefined) delete process.env.DESIGN_PREVIEW;
    const result = getServerSideProps();
    expect('notFound' in result).toBe(!shown);
  });
});
