import http from 'node:http';
import { closeLimits } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { close, createProxy, listen } from './support';

type Seen = { url: string; headers: http.IncomingHttpHeaders; body: Buffer };

const STRIPE = '/api/core/v1/webhooks/stripe';
const RAZORPAY = '/api/core/v1/webhooks/razorpay';
// The spaces, the order of the keys and the bytes that are not UTF-8 must stay.
const RAW = Buffer.concat([
  Buffer.from('{ "b":1,\r\n  "a" : "caf\u00e9" }\n'),
  Buffer.from([0xff, 0x00, 0xfe]),
]);

let seen: Seen[] = [];
let status = 200;
let core: http.Server;
let proxy: http.Server;
let port: number;

beforeAll(async () => {
  core = http.createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      seen.push({
        url: req.url as string,
        headers: req.headers,
        body: Buffer.concat(chunks),
      });
      res.statusCode = status;
      res.setHeader('content-type', 'application/json');
      res.end('{"received":true}');
    });
  });
  process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
  proxy = createProxy();
  port = await listen(proxy);
});

beforeEach(() => {
  seen = [];
  status = 200;
});

afterAll(async () => {
  await close(proxy);
  await close(core);
  await closeLimits();
  await prisma.$disconnect();
});

const post = (path: string, body: Buffer, headers = {}, method = 'POST') =>
  new Promise<{ status: number; body: string }>((resolve, reject) => {
    const request = http.request(
      {
        host: '127.0.0.1',
        port,
        path,
        method,
        headers: { 'content-length': body.length, ...headers },
      },
      (response) => {
        let text = '';
        response.on('data', (chunk) => (text += chunk));
        response.on('end', () =>
          resolve({ status: response.statusCode as number, body: text })
        );
      }
    );
    request.on('error', reject);
    request.end(body);
  });

it.each([
  [STRIPE, { 'stripe-signature': 't=1,v1=ab,v1=cd' }],
  [
    RAZORPAY,
    { 'x-razorpay-signature': 'ab12', 'x-razorpay-event-id': 'event-1' },
  ],
])('sends the raw bytes and the signature to %s', async (path, signature) => {
  const reply = await post(path, RAW, {
    ...signature,
    'content-type': 'application/json',
    cookie: 'a=b',
    authorization: 'Bearer false',
    'x-account-id': 'team',
  });
  expect(reply).toEqual({ status: 200, body: '{"received":true}' });
  expect(seen).toHaveLength(1);
  expect(seen[0].url).toBe(path.replace('/api/core', ''));
  expect(seen[0].body.equals(RAW)).toBe(true);
  expect(seen[0].headers).toMatchObject({
    ...signature,
    'content-type': 'application/json',
  });
  for (const name of ['cookie', 'authorization', 'x-account-id'])
    expect(seen[0].headers[name]).toBeUndefined();
});

it('gives the status of the core service, so that the provider tries again', async () => {
  status = 500;
  expect((await post(STRIPE, RAW)).status).toBe(500);
});

it('refuses a large body', async () => {
  const reply = await post(STRIPE, Buffer.alloc(1024 * 1024 + 1));
  expect(reply.status).toBe(413);
  expect(seen).toHaveLength(0);
  expect((await post(STRIPE, Buffer.alloc(1024 * 1024))).status).toBe(200);
});

it('opens no other path and no other method', async () => {
  for (const path of [
    '/api/core/v1/webhooks',
    '/api/core/v1/webhooks/other',
    '/api/core/v1/webhooks/toString',
    `${STRIPE}/more`,
    `${STRIPE}?a=b`,
    '/api/core/v1/webhooks/strip%65',
    '/api/core/v1/payments/checkout',
  ])
    expect((await post(path, RAW)).status).toBe(403);
  for (const method of ['PUT', 'DELETE'])
    expect((await post(STRIPE, RAW, {}, method)).status).toBe(403);
  expect((await post(STRIPE, Buffer.alloc(0), {}, 'GET')).status).toBe(401);
  expect(seen).toHaveLength(0);
});
