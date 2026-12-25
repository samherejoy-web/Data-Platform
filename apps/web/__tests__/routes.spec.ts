import { readdirSync } from 'node:fs';
import path from 'node:path';
import { prisma } from '@/lib/prisma';
import { createUser, sessionCookie } from './core/support';
import { call, route } from './support';

const root = path.join(__dirname, '../pages/api');
const all = readdirSync(root, { recursive: true, encoding: 'utf8' })
  .filter((name) => name.endsWith('.ts'))
  .map((name) => name.replace(/\.ts$/, ''))
  // The proxy has its own tests.
  .filter((name) => !name.startsWith('core/'));
// Other servers call these. They have a signature, a secret or a one-time code.
const forOtherSites = /^(oauth|scim|webhooks)\/|^auth\/sso\/acs$/;
const kit = all.filter((name) => !forOtherSites.test(name));

afterAll(() => prisma.$disconnect());

it('finds the routes', () => expect(kit.length).toBeGreaterThan(20));

it.each(kit)('%s refuses a change from another site', async (name) => {
  const cookie = await sessionCookie((await createUser()).id);
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE'])
    for (const origin of ['http://evil.example', 'null']) {
      const reply = await call(route(name), {
        method,
        cookie,
        headers: { origin },
        body: {},
        query: { slug: 'x', id: 'x' },
      });
      expect([403, 404, 405]).toContain(reply.status);
      if (reply.status === 403)
        expect(reply.json.error.code).toBe('bad_origin');
      expect(Object.keys(reply.json.error).sort()).toEqual([
        'code',
        'fields',
        'message',
      ]);
    }
});

it.each([
  ['auth/join', 'POST', { email: 'x' }, 422, 'validation_error', 'name'],
  ['password', 'PUT', {}, 422, 'validation_error', 'currentPassword'],
  ['teams/index', 'POST', {}, 422, 'validation_error', 'name'],
  [
    'auth/reset-password',
    'POST',
    { password: 'x' },
    422,
    'validation_error',
    'token',
  ],
] as const)(
  '%s names the wrong fields',
  async (name, method, body, status, code, field) => {
    const reply = await call(route(name), {
      method,
      body,
      cookie: await sessionCookie((await createUser()).id),
    });
    expect(reply.status).toBe(status);
    expect(reply.json.error.code).toBe(code);
    expect(typeof reply.json.error.fields[field]).toBe('string');
  }
);

it.each(['teams/index', 'sessions/index', 'users', 'password', 'idp'])(
  '%s gives 401 without a session',
  async (name) => {
    const method = { users: 'PUT', password: 'PUT' }[name] ?? 'GET';
    const reply = await call(route(name), {
      method,
      ...(method === 'PUT' && { body: { name: 'x' } }),
    });
    expect(reply.status).toBe(401);
    expect(reply.json.error.code).toBe('unauthorized');
  }
);
