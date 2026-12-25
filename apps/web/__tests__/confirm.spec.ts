import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import { createPasswordReset } from 'models/passwordReset';
import { getServerSideProps } from 'pages/auth/confirm-email-token';
import { getServerSideProps as resetPage } from 'pages/auth/reset-password/[token]';
import env from '@/lib/env';
import { LIMITS } from '@/lib/limits';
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
  // All tests of this file come from one address.
  LIMITS.confirm.address!.max = 1000;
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

// The click on the button of the page.
const open = async (token: string): Promise<string> => {
  const reply = await post('auth/confirm-email', { token });
  expect(reply.status).toBe(200);
  return reply.json.data.next;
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

it('a mail scanner that only loads the page changes nothing', async () => {
  const email = newEmail();
  await join(email, 'the-owner-password');
  const [token] = await tokens(email, 1);
  const read = () => prisma.user.findUniqueOrThrow({ where: { email } });
  const before = await read();
  for (let i = 0; i < 2; i++) {
    const page: any = await getServerSideProps({ query: { token } } as any);
    expect(page.props.token).toBe(token);
  }
  expect((await call(route('auth/confirm-email'), {})).status).toBe(405);
  expect(await read()).toEqual(before);
  expect(await tokens(email, 1)).toEqual([token]);
  expect(await open(token)).toBe('/auth/login?success=email-confirmed');
});

it('the page does not exist without a token', async () => {
  for (const query of [{}, { token: '' }, { token: ['a', 'b'] }])
    expect(await getServerSideProps({ query } as any)).toEqual({
      notFound: true,
    });
});

it('the owner sees and changes the name of the first sign-up', async () => {
  const email = newEmail();
  await join(email, 'the-attacker-password', { name: 'A Stranger' });
  await tokens(email, 1);
  await join(email, 'the-owner-password', { name: 'The Owner' });
  const next = await open((await tokens(email, 2))[1]);
  const token = next.split('/').at(-1) as string;
  const page: any = await resetPage({ params: { token } } as any);
  expect(page.props.name).toBe('A Stranger');
  const reply = await post('auth/reset-password', {
    token,
    password: 'the-new-password',
    name: 'The Owner',
  });
  expect(reply.status).toBe(200);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  expect(user.name).toBe('The Owner');
  // The link is used, so the page shows nothing about the account.
  const used: any = await resetPage({ params: { token } } as any);
  expect(used.props.name).toBeNull();
});

it('a usual reset does not show or change the name', async () => {
  const email = newEmail();
  await prisma.user.create({ data: { name: 'Owner', email, password: 'x' } });
  const token = await createPasswordReset(email);
  const page: any = await resetPage({ params: { token } } as any);
  expect(page.props.name).toBeNull();
  await post('auth/reset-password', {
    token,
    password: 'the-new-password',
    name: 'Somebody else',
  });
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  expect(user.name).toBe('Owner');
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

it('two equal requests at the same time use a link one time', async () => {
  for (let i = 0; i < 5; i++) {
    const email = newEmail();
    await join(email, 'the-owner-password');
    const [token] = await tokens(email, 1);
    const next = await Promise.all([open(token), open(token)]);
    expect(next.sort()).toEqual([
      '/auth/login?error=token-not-found',
      '/auth/login?success=email-confirmed',
    ]);
  }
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
