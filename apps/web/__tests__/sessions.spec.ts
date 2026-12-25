import { randomUUID } from 'node:crypto';
import type http from 'node:http';
import resetPassword from 'pages/api/auth/reset-password';
import signOut from 'pages/api/auth/custom-signout';
import password from 'pages/api/password';
import * as sessions from 'pages/api/sessions/index';
import * as oneSession from 'pages/api/sessions/[id]';
import { hashPassword } from '@/lib/auth';
import { prisma } from '@/lib/prisma';
import {
  close,
  createProxy,
  createUser,
  listen,
  send,
  sessionCookie,
} from './core/support';
import { call, route } from './support';

const PASSWORD = 'the-old-password';

let proxy: http.Server;
let port: number;
let user: Awaited<ReturnType<typeof createUser>>;

beforeAll(async () => {
  proxy = createProxy();
  port = await listen(proxy);
});

beforeEach(async () => {
  user = await prisma.user.update({
    where: { id: (await createUser()).id },
    data: { password: await hashPassword(PASSWORD), emailVerified: new Date() },
  });
});

afterAll(async () => {
  await close(proxy);
  await prisma.$disconnect();
});

const login = () =>
  call(route('auth/login'), {
    method: 'POST',
    body: { email: user.email, password: PASSWORD },
  });

// 200 or 502 means that the proxy accepts the session. No core service runs here.
const isOpen = async (cookie: string) => {
  const list = await call(sessions, { cookie });
  const core = await send(port, '/api/core/v1/me', { headers: { cookie } });
  expect(list.status === 200).toBe(core.status !== 401);
  return list.status === 200;
};

const cookieOf = (reply: { headers: http.IncomingHttpHeaders }) => {
  const [cookie] = reply.headers['set-cookie'] as string[];
  return { cookie: cookie.split(';')[0], attributes: cookie.split('; ') };
};

it('signs in with a new token each time, and stores only its hash', async () => {
  const replies = [await login(), await login()];
  const tokens = replies.map((reply) => {
    expect(reply.status).toBe(200);
    const { cookie, attributes } = cookieOf(reply);
    expect(attributes).toEqual(
      expect.arrayContaining(['Path=/', 'HttpOnly', 'SameSite=Lax'])
    );
    expect(attributes).not.toContain('Secure');
    return cookie.split('=')[1];
  });
  expect(tokens[0]).not.toBe(tokens[1]);
  const rows = await prisma.session.findMany({ where: { userId: user.id } });
  expect(rows).toHaveLength(2);
  for (const token of tokens) {
    expect(token.length).toBeGreaterThanOrEqual(32);
    expect(JSON.stringify(rows)).not.toContain(token);
  }
  expect(await isOpen(cookieOf(replies[0]).cookie)).toBe(true);
});

it('makes no session when the password changes during the check', async () => {
  const { password: old } = await prisma.user.findUniqueOrThrow({
    where: { id: user.id },
  });
  const slow = jest
    .spyOn(prisma.user, 'findUnique')
    .mockResolvedValueOnce({ ...user, password: old } as never);
  await prisma.user.update({
    where: { id: user.id },
    data: { password: await hashPassword('the-new-password') },
  });
  expect((await login()).status).toBe(401);
  slow.mockRestore();
  expect(await prisma.session.count({ where: { userId: user.id } })).toBe(0);
});

it('makes no session while a password reset is open', async () => {
  let reply: ReturnType<typeof login> | undefined;
  const hash = await hashPassword('the-new-password');
  await prisma.$transaction(
    async (tx) => {
      await tx.user.update({
        where: { id: user.id },
        data: { password: hash },
      });
      await tx.session.deleteMany({ where: { userId: user.id } });
      // The login reads the old hash, and then it must wait for this transaction.
      reply = login();
      await new Promise((resolve) => setTimeout(resolve, 2500));
    },
    { timeout: 10_000 }
  );
  expect((await reply!).status).toBe(401);
  expect(await prisma.session.count({ where: { userId: user.id } })).toBe(0);
});

it('a password change cannot replace a reset that ended first', async () => {
  const cookie = await sessionCookie(user.id);
  const hash = await hashPassword('the-owner-password');
  const { password: old } = await prisma.user.findUniqueOrThrow({
    where: { id: user.id },
  });
  const slow = jest
    .spyOn(prisma.user, 'findUniqueOrThrow')
    .mockResolvedValueOnce({ ...user, password: old } as never);
  await prisma.user.update({
    where: { id: user.id },
    data: { password: hash },
  });
  const reply = await call(password, {
    method: 'PUT',
    cookie,
    body: { currentPassword: PASSWORD, newPassword: 'the-thief-password' },
  });
  slow.mockRestore();
  expect(reply.status).toBe(400);
  const now = await prisma.user.findUniqueOrThrow({ where: { id: user.id } });
  expect(now.password).toBe(hash);
});

it('uses a secure cookie on an https site', async () => {
  const saved = [process.env.APP_URL, process.env.NEXTAUTH_URL];
  process.env.APP_URL = process.env.NEXTAUTH_URL = 'https://web.example';
  try {
    jest.resetModules();
    const reply = await login();
    const { cookie, attributes } = cookieOf(reply);
    expect(cookie).toMatch(/^__Secure-next-auth\.session-token=/);
    expect(attributes).toContain('Secure');
  } finally {
    [process.env.APP_URL, process.env.NEXTAUTH_URL] = saved;
    jest.resetModules();
  }
});

it('ends the old session of the browser at a new sign-in', async () => {
  const first = cookieOf(await login()).cookie;
  await call(route('auth/login'), {
    method: 'POST',
    cookie: first,
    body: { email: user.email, password: PASSWORD },
  });
  expect(await isOpen(first)).toBe(false);
});

it('ends a stolen session when the password is reset', async () => {
  const stolen = await sessionCookie(user.id);
  expect(await isOpen(stolen)).toBe(true);
  const tokens = [randomUUID(), randomUUID()];
  for (const token of tokens)
    await prisma.passwordReset.create({
      data: {
        email: user.email,
        token,
        expiresAt: new Date(Date.now() + 60_000),
      },
    });
  const reset = (token: string) =>
    call(resetPassword, {
      method: 'POST',
      body: { token, password: 'the-new-password' },
    });
  expect((await reset(tokens[0])).status).toBe(200);
  expect(await isOpen(stolen)).toBe(false);
  // The other links of this account end also.
  expect((await reset(tokens[1])).status).toBe(422);
});

it('ends all other sessions when the password changes', async () => {
  const own = await sessionCookie(user.id);
  const stolen = await sessionCookie(user.id);
  const reply = await call(password, {
    method: 'PUT',
    cookie: own,
    body: { currentPassword: PASSWORD, newPassword: 'the-new-password' },
  });
  expect(reply.status).toBe(200);
  expect(await isOpen(stolen)).toBe(false);
  expect(await isOpen(own)).toBe(true);
});

it('gives 400 for a wrong current password', async () => {
  const reply = await call(password, {
    method: 'PUT',
    cookie: await sessionCookie(user.id),
    body: { currentPassword: 'not-this-one', newPassword: 'the-new-password' },
  });
  expect(reply.status).toBe(400);
  expect(reply.json.error.code).toBe('wrong_password');
});

it('ends all sessions of a removed user', async () => {
  const cookie = await sessionCookie(user.id);
  await prisma.user.delete({ where: { id: user.id } });
  expect(await isOpen(cookie)).toBe(false);
});

it('ends the session at sign-out', async () => {
  const cookie = await sessionCookie(user.id);
  expect((await call(signOut, { method: 'POST', cookie })).status).toBe(200);
  expect(await isOpen(cookie)).toBe(false);
});

describe('the list of sessions', () => {
  it('shows the sessions of this person, without tokens', async () => {
    const cookie = await sessionCookie(user.id);
    await sessionCookie(user.id);
    await sessionCookie((await createUser()).id);
    const reply = await call(sessions, { cookie });
    expect(reply.json.data).toHaveLength(2);
    const current = reply.json.data.filter(
      (item: { isCurrent: boolean }) => item.isCurrent
    );
    expect(current).toHaveLength(1);
    expect(reply.body).not.toContain(cookie.split('=')[1]);
    const rows = await prisma.session.findMany({ where: { userId: user.id } });
    for (const row of rows) expect(reply.body).not.toContain(row.sessionToken);
    expect(rows.map((row) => row.id)).toContain(current[0].id);
  });

  it('can end one session, but not one of another person', async () => {
    const cookie = await sessionCookie(user.id);
    const other = await sessionCookie(user.id);
    const stranger = await createUser();
    const foreign = await sessionCookie(stranger.id);
    const { data } = (await call(sessions, { cookie })).json;
    const { id } = data.find((item: { isCurrent: boolean }) => !item.isCurrent);
    const end = (value: string) =>
      call(oneSession, { method: 'DELETE', cookie, query: { id: value } });
    expect((await end(id)).status).toBe(204);
    expect(await isOpen(other)).toBe(false);
    const row = await prisma.session.findFirstOrThrow({
      where: { userId: stranger.id },
    });
    expect((await end(row.id)).status).toBe(404);
    expect(await isOpen(foreign)).toBe(true);
    expect(await isOpen(cookie)).toBe(true);
  });

  it('can end all sessions', async () => {
    const cookies = [
      await sessionCookie(user.id),
      await sessionCookie(user.id),
    ];
    const reply = await call(sessions, {
      method: 'DELETE',
      cookie: cookies[0],
    });
    expect(reply.status).toBe(204);
    for (const cookie of cookies) expect(await isOpen(cookie)).toBe(false);
  });
});
