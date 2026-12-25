import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import { getServerSideProps } from 'pages/auth/confirm-email-token';
import env from '@/lib/env';
import { authOptions } from '@/lib/nextAuth';
import { prisma } from '@/lib/prisma';
import { createTeam, createUser, sessionCookie } from './core/support';
import { call, route } from './support';

jest.mock('@/lib/email/sendEmail', () => ({ sendEmail: jest.fn() }));
// Jest cannot run the import() in this function. The browser tests read the real mails.
jest.mock('@react-email/render', () => ({
  ...jest.requireActual('@react-email/render'),
  render: async () => 'html',
}));

beforeEach(() => {
  env.confirmEmail = true;
});

afterAll(() => prisma.$disconnect());

const post = (name: string, body: object) =>
  call(route(name), { method: 'POST', body });

const join = async (email: string, password: string, more: object = {}) => {
  const reply = await post('auth/join', {
    name: 'Somebody',
    email,
    password,
    team: 'A team',
    ...more,
  });
  expect(reply.status).toBe(201);
};

const login = async (email: string, password: string) =>
  (await post('auth/login', { email, password })).status;

// The route sends the mail after its answer.
const tokens = async (identifier: string, count: number) => {
  for (let i = 0; i < 100; i++) {
    const rows = await prisma.verificationToken.findMany({
      where: { identifier },
    });
    if (rows.length >= count) return rows.map((row) => row.token);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error('No mail');
};

const open = async (token: string): Promise<string> => {
  const result: any = await getServerSideProps({ query: { token } } as any);
  return result.redirect.destination;
};

const newEmail = () => `${randomUUID()}@company.example`;

it('confirms the password of the only sign-up', async () => {
  const email = newEmail();
  await join(email, 'the-owner-password');
  const [token] = await tokens(email, 1);
  expect(await open(token)).toBe('/auth/login?success=email-confirmed');
  expect(await login(email, 'the-owner-password')).toBe(200);
  expect(await open(token)).toContain('token-not-found');
});

it.each([
  ['before', ['the-attacker-password', 'the-owner-password']],
  ['after', ['the-owner-password', 'the-attacker-password']],
])(
  'a stranger who signs up %s the owner has no password',
  async (_when, passwords) => {
    for (const index of [0, 1]) {
      const email = newEmail();
      await join(email, passwords[0]);
      await tokens(email, 1);
      await join(email, passwords[1]);
      const links = await tokens(email, 2);

      // The link shows who the owner is, so the owner selects the password now.
      const next = await open(links[index]);
      expect(next).toMatch(/^\/auth\/reset-password\//);
      for (const password of passwords)
        expect(await login(email, password)).toBe(401);
      const reply = await post('auth/reset-password', {
        token: next.split('/').at(-1),
        password: 'the-new-password',
      });
      expect(reply.status).toBe(200);
      expect(await login(email, 'the-new-password')).toBe(200);
      // The other link does nothing now.
      expect(await open(links[1 - index])).toContain('token-not-found');
    }
  }
);

it('a stranger cannot remove the password of a confirmed account', async () => {
  const email = newEmail();
  await join(email, 'the-owner-password');
  await open((await tokens(email, 1))[0]);
  await join(email, 'the-attacker-password');
  expect(await login(email, 'the-owner-password')).toBe(200);
});

it('a stranger cannot remove a password when nobody confirms emails', async () => {
  env.confirmEmail = false;
  const email = newEmail();
  await join(email, 'the-owner-password');
  await join(email, 'the-attacker-password');
  expect(await login(email, 'the-owner-password')).toBe(200);
});

it('an invitation by email gives the account to the person who joins', async () => {
  const email = newEmail();
  await join(email, 'the-attacker-password');
  const [old] = await tokens(email, 1);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  await sessionCookie(user.id);
  const { token: inviteToken } = await prisma.invitation.create({
    data: {
      teamId: (await createTeam()).id,
      invitedBy: (await createUser()).id,
      role: Role.MEMBER,
      email,
      sentViaEmail: true,
      token: randomUUID(),
      expires: new Date(Date.now() + 60_000),
    },
  });
  await join(email, 'the-owner-password', { inviteToken, name: 'The Owner' });
  const now = await prisma.user.findUniqueOrThrow({
    where: { email },
    include: { sessions: true },
  });
  expect(now).toMatchObject({ id: user.id, name: 'The Owner', sessions: [] });
  expect(await login(email, 'the-attacker-password')).toBe(401);
  expect(await login(email, 'the-owner-password')).toBe(200);
  expect(await open(old)).toContain('token-not-found');
});

it('the sign-in with a link removes the password of a stranger', async () => {
  const email = newEmail();
  await join(email, 'the-attacker-password');
  await tokens(email, 1);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  await sessionCookie(user.id);
  const signIn = (request: boolean) =>
    authOptions.callbacks!.signIn!({
      user,
      account: { provider: 'email', type: 'email', providerAccountId: email },
      ...(request && { email: { verificationRequest: true } }),
    });
  const now = () =>
    prisma.user.findUniqueOrThrow({
      where: { email },
      include: { sessions: true },
    });

  // A request for a link proves nothing, so it changes nothing.
  expect(await signIn(true)).toBe(true);
  expect((await now()).password).toBe(user.password);
  expect((await now()).emailVerified).toBeNull();

  // The person opened the link.
  expect(await signIn(false)).toBe(true);
  expect(await now()).toMatchObject({ password: null, sessions: [] });
  expect((await now()).emailVerified).not.toBeNull();
  expect(await login(email, 'the-attacker-password')).toBe(401);
});

it('the sign-in with a link keeps the password of a confirmed account', async () => {
  const email = newEmail();
  await join(email, 'the-owner-password');
  await open((await tokens(email, 1))[0]);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  await authOptions.callbacks!.signIn!({
    user,
    account: { provider: 'email', type: 'email', providerAccountId: email },
  });
  expect(await login(email, 'the-owner-password')).toBe(200);
});

it('two links of one person can open at the same time', async () => {
  for (let i = 0; i < 10; i++) {
    const email = newEmail();
    await prisma.user.create({ data: { name: 'Owner', email, password: 'x' } });
    const links = [randomUUID(), randomUUID()];
    for (const token of links)
      await prisma.verificationToken.create({
        data: {
          identifier: email,
          token,
          expires: new Date(Date.now() + 60_000),
        },
      });
    const next = await Promise.all(links.map(open));
    expect(next).toContain('/auth/login?success=email-confirmed');
  }
});
