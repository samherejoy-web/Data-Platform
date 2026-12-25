import { randomUUID } from 'node:crypto';
import http from 'node:http';
import { Role } from '@prisma/client';
import { PLACES_PER_ADDRESS, hashPassword } from '@/lib/auth';
import { clientAddress } from '@/lib/client-address';
import env from '@/lib/env';
import { LIMITS } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import {
  addMember,
  close,
  createProxy,
  createTeam,
  createUser,
  listen,
  send,
  sessionCookie,
} from './core/support';
import { call, route } from './support';

jest.mock('@/lib/email/sendEmail', () => ({ sendEmail: jest.fn() }));
// Jest cannot run the import() in this function. The browser tests read the real mails.
jest.mock('@react-email/render', () => ({
  ...jest.requireActual('@react-email/render'),
  render: async () => 'html',
}));

const defaults = structuredClone(LIMITS);

beforeEach(() => {
  Object.assign(LIMITS, structuredClone(defaults));
  // The test is the proxy, so each test can have its own address.
  env.trustedProxies = ['127.0.0.1'];
});

afterAll(async () => {
  await prisma.$disconnect();
});

let next = 0;
const newAddress = () => `2001:db8:${(++next).toString(16)}::1`;

const post = (
  name: string,
  body: object,
  address = newAddress(),
  options: object = {}
) =>
  call(route(name), {
    method: 'POST',
    body,
    headers: { 'x-forwarded-for': address },
    ...options,
  });

const makeUser = async () =>
  prisma.user.update({
    where: { id: (await createUser()).id },
    data: {
      password: await hashPassword('the-password'),
      emailVerified: new Date(),
    },
  });

describe('login', () => {
  const login = (email: string, password: string, address?: string) =>
    post('auth/login', { email, password }, address);

  it('stops after five wrong passwords, but only for this address', async () => {
    const { email } = await makeUser();
    const attacker = newAddress();
    for (let i = 0; i < 5; i++)
      expect((await login(email, 'wrong-password', attacker)).status).toBe(401);
    for (const password of ['wrong-password', 'the-password']) {
      const reply = await login(email, password, attacker);
      expect(reply.status).toBe(429);
      expect(reply.json.error.code).toBe('too_many_requests');
      expect(Number(reply.headers['retry-after'])).toBeGreaterThan(0);
    }
    // The owner can still sign in.
    expect((await login(email, 'the-password')).status).toBe(200);
  });

  it('starts again after a correct password', async () => {
    const { email } = await makeUser();
    const address = newAddress();
    for (let round = 0; round < 3; round++) {
      for (let i = 0; i < 3; i++) await login(email, 'wrong-password', address);
      expect((await login(email, 'the-password', address)).status).toBe(200);
    }
  });

  it('counts all accounts of one address', async () => {
    LIMITS.login.address!.max = 3;
    const address = newAddress();
    const attempt = () => login(`${randomUUID()}@a.example`, 'wrong', address);
    for (let i = 0; i < 3; i++) expect((await attempt()).status).toBe(401);
    expect((await attempt()).status).toBe(429);
  });

  it('counts one account from many addresses', async () => {
    LIMITS.login.account!.max = 3;
    const { email } = await makeUser();
    for (let i = 0; i < 3; i++) await login(email, 'wrong-password');
    expect((await login(email, 'wrong-password')).status).toBe(429);
  });
});

describe('many requests at one time', () => {
  it('do not turn the limits off', async () => {
    const { email } = await makeUser();
    const attacker = newAddress();
    const log = jest.spyOn(console, 'error').mockImplementation();
    // Other people sign in at the same time.
    const others = Array.from({ length: 6 }, () => hashPassword('a-text'));
    const replies = await Promise.all(
      Array.from({ length: 20 }, () =>
        post('auth/login', { email, password: 'wrong-password' }, attacker)
      )
    );
    await Promise.all(others);
    const faults = JSON.stringify(log.mock.calls);
    log.mockRestore();
    const count = (status: number) =>
      replies.filter((reply) => reply.status === status).length;
    expect([count(401), count(429)]).toEqual([5, 15]);
    expect(faults).not.toContain('rate limit');
  });

  it('do not stop the server during a password check', async () => {
    let longest = 0;
    let last = Date.now();
    const timer = setInterval(() => {
      longest = Math.max(longest, Date.now() - last);
      last = Date.now();
    }, 5);
    await Promise.all(Array.from({ length: 6 }, () => hashPassword('a-text')));
    clearInterval(timer);
    expect(longest).toBeLessThan(250);
  });
});

describe('the places for password checks', () => {
  const login = (email: string, password: string, address?: string) =>
    post('auth/login', { email, password }, address);

  it('one address cannot fill all places', async () => {
    const { email } = await makeUser();
    const attacker = newAddress();
    const attack = Array.from({ length: 70 }, () =>
      login(`${randomUUID()}@a.example`, 'wrong-password', attacker)
    );
    // The attack is in the queue when the first answers come.
    await Promise.race(attack);
    expect((await login(email, 'the-password')).status).toBe(200);
    const replies = (await Promise.all(attack)).map((reply) => reply.status);
    expect(new Set(replies)).toEqual(new Set([401, 503]));
    expect(replies.filter((status) => status === 401).length).toBeLessThan(35);
  });

  it('a refusal without a check does not use an attempt', async () => {
    const { email } = await makeUser();
    const address = newAddress();
    LIMITS.login.pair!.max = 2;
    const key = clientAddress({
      socket: { remoteAddress: address },
      headers: {},
    } as http.IncomingMessage);
    const full = Array.from({ length: PLACES_PER_ADDRESS }, () =>
      hashPassword('a-text', key)
    );
    for (let i = 0; i < 4; i++)
      expect((await login(email, 'the-password', address)).status).toBe(503);
    await Promise.all(full);
    expect((await login(email, 'the-password', address)).status).toBe(200);
  });
});

describe('the address', () => {
  const attempts = async (addresses: string[]) => {
    LIMITS.forgot.address!.max = 2;
    const replies: number[] = [];
    for (const address of addresses)
      replies.push(
        (
          await post(
            'auth/forgot-password',
            { email: `${randomUUID()}@a.example` },
            address
          )
        ).status
      );
    return replies;
  };

  it('is the socket address when no proxy is in the settings', async () => {
    env.trustedProxies = [];
    const replies = await attempts([newAddress(), newAddress(), newAddress()]);
    expect(replies.at(-1)).toBe(429);
  });

  it('is the last address that a known proxy did not add itself', async () => {
    env.trustedProxies = ['127.0.0.0/8', '10.0.0.0/8'];
    const real = newAddress();
    expect(
      await attempts([
        `${newAddress()}, ${real}, 10.0.0.1`,
        `${newAddress()}, ${real}, 10.0.0.2`,
        `${newAddress()}, ${real}`,
      ])
    ).toEqual([200, 200, 429]);
  });

  it('joins the addresses of one IPv6 network', async () => {
    const network = newAddress().replace('::1', '');
    expect(
      await attempts([`${network}:0::1`, `${network}:0::2`, `${network}:0::3`])
    ).toEqual([200, 200, 429]);
  });
});

describe('other routes', () => {
  const email = () => `${randomUUID()}@a.example`;
  const join = (address: string) => ({
    name: 'Somebody',
    email: address,
    password: 'a-long-password',
    team: 'A team',
  });
  type Case = [
    keyof typeof LIMITS,
    string,
    ((email: string) => object) | undefined,
  ];

  it.each<Case>([
    ['join', 'auth/join', join],
    ['forgot', 'auth/forgot-password', (address) => ({ email: address })],
    ['resend', 'auth/resend-email-token', (address) => ({ email: address })],
  ])(
    '%s has a limit for the address and the account',
    async (name, path, body) => {
      LIMITS[name] = {
        address: { max: 2, seconds: 60 },
        account: { max: 2, seconds: 60 },
      };
      const address = newAddress();
      const account = email();
      const make = body as (email: string) => object;
      for (let i = 0; i < 2; i++)
        expect((await post(path, make(email()), address)).status).not.toBe(429);
      expect((await post(path, make(email()), address)).status).toBe(429);
      for (let i = 0; i < 2; i++)
        expect((await post(path, make(account))).status).not.toBe(429);
      expect((await post(path, make(account.toUpperCase()))).status).toBe(429);
    }
  );

  it('sso has a limit for the address, so nobody can block a person', async () => {
    LIMITS.sso.address!.max = 25;
    const attacker = newAddress();
    const account = email();
    const attempt = async (address?: string) =>
      (await post('auth/sso/verify', { email: account }, address)).status;
    for (let i = 0; i < 25; i++) expect(await attempt(attacker)).toBe(404);
    expect(await attempt(attacker)).toBe(429);
    expect(await attempt()).toBe(404);
  });

  it('the sign-in with a link counts only real emails', async () => {
    for (const address of ['ann@a.example,1', 'ann@a.example, b@b.example'])
      expect(
        (
          await post('auth/[...nextauth]', { email: address }, undefined, {
            query: { nextauth: ['signin', 'email'] },
          })
        ).status
      ).toBe(422);
  });

  it.each([
    ['reset', 'auth/reset-password', 422],
    ['confirm', 'auth/confirm-email', 200],
  ] as const)(
    '%s has a limit for the address',
    async (name, path, normal) => {
      LIMITS[name].address!.max = 2;
      const address = newAddress();
      const body = { token: randomUUID(), password: 'a-long-password' };
      const attempt = async () => (await post(path, body, address)).status;
      expect([await attempt(), await attempt(), await attempt()]).toEqual([
        normal,
        normal,
        429,
      ]);
    }
  );

  it('invitations have a limit for the person', async () => {
    LIMITS.invite.account!.max = 2;
    const team = await createTeam();
    const owner = await createUser();
    await addMember(team.id, owner.id, Role.OWNER);
    const cookie = await sessionCookie(owner.id);
    const attempt = async () =>
      (
        await post(
          'teams/[slug]/invitations',
          { email: email(), role: 'MEMBER', sentViaEmail: true },
          undefined,
          { cookie, query: { slug: team.slug } }
        )
      ).status;
    expect([await attempt(), await attempt(), await attempt()]).toEqual([
      204, 204, 429,
    ]);
  });

  it('the core proxy has a limit for the person', async () => {
    LIMITS.core.account!.max = 2;
    const core = http.createServer((_req, res) => res.end('{}'));
    process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
    const proxy = createProxy();
    const port = await listen(proxy);
    const cookie = await sessionCookie((await createUser()).id);
    const attempt = async () =>
      send(port, '/api/core/v1/me', { headers: { cookie } });
    expect([(await attempt()).status, (await attempt()).status]).toEqual([
      200, 200,
    ]);
    const refused = await attempt();
    expect(refused.status).toBe(429);
    expect(refused.headers['retry-after']).toBeTruthy();
    await close(proxy);
    await close(core);
  });
});
