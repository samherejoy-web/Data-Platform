import http from 'node:http';
import { sendEmail } from '@/lib/email/sendEmail';
import env from '@/lib/env';
import { LIMITS } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { decodeJwt } from 'jose';
import { close, listen } from './core/support';
import { call, route } from './support';

jest.mock('@/lib/email/sendEmail', () => ({ sendEmail: jest.fn() }));
// Jest cannot run the import() in this function.
jest.mock('@react-email/render', () => ({
  ...jest.requireActual('@react-email/render'),
  render: async (mail: React.ReactElement) =>
    jest.requireActual('react-dom/server').renderToStaticMarkup(mail),
}));

type Seen = { url: string; token: string; body: any };
let seen: Seen[] = [];
let answer = { status: 201, body: { token: 'the-secret-token' } as object };
const saved = process.env.PL_CORE_URL;
const core = http.createServer(async (req, res) => {
  let text = '';
  for await (const chunk of req) text += chunk;
  // The page also asks for the brand.
  if (!req.url?.startsWith('/v1/opt-out')) return res.writeHead(404).end();
  seen.push({
    url: req.url,
    token: req.headers.authorization!.replace('Bearer ', ''),
    body: JSON.parse(text),
  });
  res.writeHead(answer.status, { 'content-type': 'application/json' });
  res.end(answer.status === 204 ? undefined : JSON.stringify(answer.body));
});

beforeAll(async () => {
  // The tests of the other files use the same address.
  LIMITS.confirm.address!.max = 1000;
  process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
});
afterAll(async () => {
  process.env.PL_CORE_URL = saved;
  await close(core);
  await prisma.$disconnect();
});
beforeEach(() => {
  seen = [];
  (sendEmail as jest.Mock).mockReset();
});

const post = (name: string, body: object, headers = {}) =>
  call(route(name), { method: 'POST', body, headers });

it('sends the link by email, and never gives the token to the browser', async () => {
  answer = { status: 201, body: { token: 'the-secret-token' } };
  const reply = await post('opt-out', { email: 'person@a.example' });
  expect([reply.status, reply.json]).toEqual([200, { data: {} }]);
  const [{ to, html }] = (sendEmail as jest.Mock).mock.calls[0];
  expect(to).toBe('person@a.example');
  expect(html).toContain('/opt-out?token=the-secret-token');
  expect(seen[0]).toMatchObject({
    url: '/v1/opt-out',
    body: { email: 'person@a.example' },
  });
  // The core service gives these routes only to this name.
  expect(decodeJwt(seen[0].token)).toMatchObject({
    sub: 'system:opt-out',
    acc: null,
    role: null,
    staff: null,
  });
});

it('tells the person if the email did not go out', async () => {
  answer = { status: 201, body: { token: 'x' } };
  (sendEmail as jest.Mock).mockRejectedValue(new Error('no mail server'));
  const reply = await post('opt-out', { email: 'person@b.example' });
  expect(reply.status).toBe(500);
  expect(reply.body).not.toContain('person');
});

it('confirms the token, and gives the message of an old link', async () => {
  answer = { status: 204, body: {} };
  const good = await post('opt-out/confirm', { token: 'abc' });
  expect([good.status, seen[0].url, seen[0].body]).toEqual([
    200,
    '/v1/opt-out/confirm',
    { token: 'abc' },
  ]);
  answer = {
    status: 410,
    body: { error: { code: 'link_ended', message: 'This link ended.' } },
  };
  const old = await post('opt-out/confirm', { token: 'abc' });
  expect([old.status, old.json.error.message]).toEqual([
    410,
    'This link ended.',
  ]);
});

it('refuses a different site and too many requests for one address', async () => {
  const email = 'often@c.example';
  answer = { status: 201, body: { token: 'x' } };
  const other = await post(
    'opt-out',
    { email },
    { origin: 'https://evil.example' }
  );
  expect(other.status).toBe(403);
  LIMITS.optOut.pair!.max = 2;
  const replies: number[] = [];
  for (let i = 0; i < 3; i++)
    replies.push((await post('opt-out', { email })).status);
  expect(replies).toEqual([200, 200, 429]);
  const refused = await post('opt-out', { email });
  expect(refused.json.error.message).toMatch(/^Too many .* in \d+ minutes\.$/);
  // A stranger cannot stop the request of the person.
  env.trustedProxies = ['127.0.0.1'];
  const person = { 'x-forwarded-for': '2001:db8:77::1' };
  expect((await post('opt-out', { email }, person)).status).toBe(200);
  expect(seen).toHaveLength(3);
});
