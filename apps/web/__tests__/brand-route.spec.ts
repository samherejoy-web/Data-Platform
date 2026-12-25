import http from 'node:http';
import { checkBrand } from '@/components/shell/BrandProvider';
import { publicBrand } from '@/lib/brand';
import { closeLimits } from '@/lib/limits';
import { close, listen } from './core/support';
import { call, route } from './support';

const KEY = `${'a'.repeat(64)}.png`;
const northline = {
  product_name: 'Northline',
  accent: '#86dcd3',
  accent_ink: '#05302c',
  logo_dark_key: KEY,
};

let core: http.Server;
let asked: { url?: string; headers: http.IncomingHttpHeaders }[];
let answer: (url: string, res: http.ServerResponse) => void;
let now: number;

beforeEach(async () => {
  asked = [];
  answer = (_url, res) => res.end(JSON.stringify(northline));
  core = http.createServer((req, res) => {
    asked.push({ url: req.url, headers: req.headers });
    answer(req.url as string, res);
  });
  process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
  // Each test starts after the end of the cache of the test before.
  now = (now ?? Date.now()) + 60_000;
  jest.spyOn(Date, 'now').mockImplementation(() => now);
});

afterEach(async () => {
  jest.restoreAllMocks();
  await close(core);
});
afterAll(closeLimits);

const asset = (key: string) =>
  call(route('brand/assets/[key]'), { query: { key }, cookie: 'secret=1' });

describe('the public brand', () => {
  it('comes from the core service, without a token or a cookie', async () => {
    const reply = await call(route('brand/index'), { cookie: 'secret=1' });
    expect(reply.status).toBe(200);
    expect(reply.json.data).toEqual(northline);
    expect(asked).toHaveLength(1);
    expect(asked[0].url).toBe('/v1/brand/public');
    expect(asked[0].headers.authorization).toBeUndefined();
    expect(asked[0].headers.cookie).toBeUndefined();
  });

  it('gives only the public fields', async () => {
    answer = (_url, res) =>
      res.end(JSON.stringify({ ...northline, sender_email: 'x@a.example' }));
    expect(await publicBrand()).toEqual(northline);
  });

  it('has a short cache', async () => {
    await Promise.all([publicBrand(), publicBrand()]);
    await publicBrand();
    expect(asked).toHaveLength(1);
    now += 5001;
    await publicBrand();
    expect(asked).toHaveLength(2);
  });

  it.each([
    ['an error', (res: http.ServerResponse) => res.writeHead(500).end('{}')],
    ['a wrong text', (res: http.ServerResponse) => res.end('<html>')],
    ['a wrong value', (res: http.ServerResponse) => res.end('null')],
    ['no answer', (res: http.ServerResponse) => res.destroy()],
  ])('is the default after %s', async (_name, reply) => {
    answer = (_url, res) => reply(res);
    expect(checkBrand(await publicBrand()).name).toBe('ProofLead');
    // A page must not wait again for a service that is down.
    await publicBrand();
    expect(asked).toHaveLength(1);
  });
});

describe('a file of the brand', () => {
  it('goes to the visitor with a type that comes from its name', async () => {
    answer = (_url, res) =>
      res.setHeader('content-type', 'text/html').end('the image');
    const reply = await asset(KEY);
    expect(reply.status).toBe(200);
    expect(reply.body).toBe('the image');
    expect(reply.headers).toMatchObject({
      'content-type': 'image/png',
      'cache-control': 'public, max-age=31536000, immutable',
      'x-content-type-options': 'nosniff',
      // A mail program on another site shows the logo.
      'cross-origin-resource-policy': 'cross-origin',
    });
    expect(reply.headers['content-security-policy']).toContain(
      "default-src 'none'"
    );
    expect(asked[0].url).toBe(`/v1/brand/public/assets/${KEY}`);
    expect(asked[0].headers.authorization).toBeUndefined();
    expect(asked[0].headers.cookie).toBeUndefined();
  });

  it.each(['x.png', `../${KEY}`, `${KEY}/x`, KEY.toUpperCase(), `${KEY}\n`])(
    'does not ask the core service for the key %j',
    async (key) => {
      const reply = await asset(key);
      expect(reply.status).toBe(404);
      expect(asked).toHaveLength(0);
    }
  );

  it('gives 404 for a file that is not public', async () => {
    answer = (_url, res) => res.writeHead(404).end('{}');
    const reply = await asset(KEY);
    expect(reply.status).toBe(404);
    expect(reply.headers['cache-control'] ?? '').not.toContain('immutable');
  });

  it('gives 502 when the core service is down', async () => {
    answer = (_url, res) => res.destroy();
    expect((await asset(KEY)).status).toBe(502);
  });
});
