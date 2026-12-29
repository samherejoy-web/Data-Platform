import { randomUUID } from 'node:crypto';
import * as idpLogin from 'pages/api/auth/idp-login';
import { prisma } from '@/lib/prisma';
import { createTeam, createUser, sessionCookie } from './core/support';
import { call, confirmDomain } from './support';

let mockProfile: object;
jest.mock('@/lib/jackson', () => ({
  __esModule: true,
  default: async () => ({
    oauthController: { token: async () => ({ access_token: 'a' }) },
  }),
}));
jest.mock('@/lib/sso/profile', () => ({
  readProfile: async () => mockProfile,
}));

afterAll(() => prisma.$disconnect());

// A link of a stranger can hold a code of the stranger.
it('asks before it signs in, and keeps the session until then', async () => {
  const team = await createTeam();
  const email = `${randomUUID()}@${randomUUID()}.example`;
  await confirmDomain(team.id, email.split('@')[1]);
  mockProfile = {
    id: '1',
    email,
    requested: { tenant: team.id, connection: 'c' },
  };
  const victim = await createUser();
  const cookie = await sessionCookie(victim.id);
  const sessions = () => prisma.session.count({ where: { userId: victim.id } });

  const asked = await call(idpLogin, {
    method: 'POST',
    cookie,
    body: { code: 'x' },
  });
  expect(asked.status).toBe(200);
  expect(asked.json.data.email).toBe(email);
  expect(asked.headers['set-cookie']).toBeUndefined();
  expect(await sessions()).toBe(1);

  const { ticket } = asked.json.data;
  for (const bad of [`${ticket}x`, ticket.replace(/^[^.]+/, victim.id)]) {
    const refused = await call(idpLogin, {
      method: 'POST',
      cookie,
      body: { ticket: bad },
    });
    expect(refused.status).toBe(401);
  }
  const done = await call(idpLogin, {
    method: 'POST',
    cookie,
    body: { ticket },
  });
  expect(done.status).toBe(200);
  expect(done.headers['set-cookie']).toBeDefined();
  expect(await sessions()).toBe(0);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  expect(await prisma.session.count({ where: { userId: user.id } })).toBe(1);
});

it('refuses an old ticket', async () => {
  const { makeTicket, readTicket } = await import('@/lib/sso/ticket');
  const ticket = makeTicket('user-1');
  expect(readTicket(ticket)).toBe('user-1');
  jest.spyOn(Date, 'now').mockReturnValue(Date.now() + 6 * 60_000);
  expect(readTicket(ticket)).toBeNull();
  jest.restoreAllMocks();
});
