/* A small server in this file replaces the public part of the core service. */
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { deflateSync, crc32 } from 'node:zlib';
import { expect, test } from '@playwright/test';
import { checkPage, watchPolicy } from './support/page-checks';

const chunk = (type: string, data: Buffer) => {
  const body = Buffer.concat([Buffer.from(type), data]);
  const size = Buffer.alloc(4);
  size.writeUInt32BE(data.length);
  const sum = Buffer.alloc(4);
  sum.writeUInt32BE(crc32(body));
  return Buffer.concat([size, body, sum]);
};

/** A real PNG file with one colour. */
const png = (width: number, height: number, color: number[]) => {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 2, 0, 0, 0], 8);
  const row = Buffer.from([0, ...Array(width).fill(color).flat()]);
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(Buffer.concat(Array(height).fill(row)))),
    chunk('IEND', Buffer.alloc(0)),
  ]);
};

const logo = Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="28">' +
    '<style>rect{fill:#86dcd3}</style><rect width="140" height="28" rx="6"/></svg>'
);
const favicon = png(32, 32, [134, 220, 211]);
const keyOf = (file: Buffer, type: string) =>
  `${createHash('sha256').update(file).digest('hex')}.${type}`;
const logoKey = keyOf(logo, 'svg');
const faviconKey = keyOf(favicon, 'png');
const files: Record<string, Buffer> = {
  [`/v1/brand/public/assets/${logoKey}`]: logo,
  [`/v1/brand/public/assets/${faviconKey}`]: favicon,
};

let core: http.Server;
let brand: Record<string, unknown> = {};
let silent = false;

test.beforeAll(async () => {
  core = http.createServer((req, res) => {
    if (silent) return;
    if (req.url === '/v1/brand/public')
      return res
        .setHeader('content-type', 'application/json')
        .end(JSON.stringify(brand));
    const file = files[req.url as string];
    return file ? res.end(file) : res.writeHead(404).end('{}');
  });
  await new Promise<void>((resolve) =>
    core.listen(Number(process.env.E2E_CORE_PORT), '127.0.0.1', resolve)
  );
});

test.afterAll(async () => {
  // The server keeps the last brand when the core service is down, and the next test needs the
  // default brand.
  brand = {};
  await expect
    .poll(
      async () => (await fetch(`${process.env.APP_URL}/api/brand`)).json(),
      { timeout: 20_000 }
    )
    .toEqual({ data: {} });
  core.closeAllConnections();
  await new Promise((resolve) => core.close(resolve));
});

// The server keeps the brand for 5 seconds.
const endOfCache = () => new Promise((resolve) => setTimeout(resolve, 5500));

test('the browser files have no code that asks the core service', () => {
  const folder = '.next/static';
  const files = fs
    .readdirSync(folder, { recursive: true, encoding: 'utf8' })
    .filter((file) => file.endsWith('.js'));
  expect(files.length).toBeGreaterThan(20);
  const found = files.filter((file) =>
    fs.readFileSync(path.join(folder, file), 'utf8').includes('/v1/brand')
  );
  expect(found).toEqual([]);
});

test('a new brand shows after one reload', async ({ page }) => {
  test.setTimeout(90_000);
  const blocked = watchPolicy(page);
  brand = { product_name: 'First Brand' };
  await endOfCache();
  await page.goto('/auth/login');
  await expect(page).toHaveTitle('Sign in | First Brand');
  const icon = page.locator('link[rel="icon"]');
  await expect(icon).toHaveAttribute('href', /^data:image\/svg\+xml,.*F/);
  await expect(page.getByRole('link', { name: 'Terms' })).toHaveCount(0);

  brand = {
    product_name: 'Northline',
    accent: '#86dcd3',
    accent_ink: '#05302c',
    logo_dark_key: logoKey,
    favicon_key: faviconKey,
    terms_url: 'https://northline.example/terms',
    privacy_url: 'https://northline.example/privacy',
  };
  await endOfCache();
  await page.reload();

  await expect(page).toHaveTitle('Sign in | Northline');
  const image = page.getByRole('img', { name: 'Northline' });
  await expect(image).toBeVisible();
  expect(
    await image.evaluate((node: HTMLImageElement) => node.naturalWidth)
  ).toBe(140);
  await expect(page.getByRole('button', { name: 'Sign in' })).toHaveCSS(
    'background-color',
    'rgb(134, 220, 211)'
  );
  await expect(icon).toHaveCount(1);
  await expect(icon).toHaveAttribute('href', `/api/brand/assets/${faviconKey}`);
  const file = await page.request.get(`/api/brand/assets/${faviconKey}`);
  expect(file.status()).toBe(200);
  expect(file.headers()['content-type']).toBe('image/png');
  expect(file.headers()['content-security-policy']).toContain(
    "default-src 'none'"
  );
  expect(file.headers()['cross-origin-resource-policy']).toBe('cross-origin');
  expect(await file.body()).toEqual(favicon);
  await expect(page.getByRole('link', { name: 'Terms' })).toHaveAttribute(
    'href',
    'https://northline.example/terms'
  );
  await expect(page.getByRole('link', { name: 'Privacy' })).toHaveAttribute(
    'href',
    'https://northline.example/privacy'
  );
  await checkPage(page, 'brand-sign-in');

  // The build makes this page, so the browser asks for the brand.
  await page.goto('/auth/no-such-page');
  await expect(page).toHaveTitle('Page not found | Northline');
  await expect(image).toBeVisible();

  // The core service accepts the connection, but does not answer.
  silent = true;
  await endOfCache();
  const start = Date.now();
  const html = await (await page.request.get('/auth/login')).text();
  expect(Date.now() - start).toBeLessThan(400);
  expect(html).toContain('Northline');
  silent = false;
  expect(blocked).toEqual([]);
});
