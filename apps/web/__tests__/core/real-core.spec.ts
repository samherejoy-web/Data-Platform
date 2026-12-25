/* The real core service checks the tokens of the web app. */
import { type ChildProcess, spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import path from 'node:path';
import { Role } from '@prisma/client';
import pg from 'pg';
import { CoreError, coreFetch } from '@/lib/core/client';
import { mintCoreToken } from '@/lib/core/token';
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
} from './support';
import { activeCookie, createStaffWithFactor } from '../staff/support';

const directory = path.resolve(__dirname, '../../../../services/core');
const asyncpg = (name: string) =>
  (process.env[name] as string).replace('postgresql:', 'postgresql+asyncpg:');

let core: ChildProcess;
let url: string;

const startCore = async () => {
  const unused = http.createServer();
  const port = await listen(unused);
  await close(unused);
  const env = {
    ...process.env,
    PL_ENV: 'test',
    PL_DATABASE_URL: asyncpg('TEST_CORE_DATABASE_URL'),
    PL_MIGRATION_DATABASE_URL: asyncpg('TEST_CORE_MIGRATION_DATABASE_URL'),
    PL_REDIS_URL: 'redis://127.0.0.1:1/0',
    PL_S3_ENDPOINT: 'http://127.0.0.1:1',
    PL_S3_BUCKET: 'test',
    PL_S3_ACCESS_KEY: 'test',
    PL_S3_SECRET_KEY: 'test',
    PL_TOKEN_PUBLIC_KEY: process.env.TEST_PUBLIC_KEY,
  };
  const uv = ['run', '--locked'];
  const migration = spawnSync('uv', [...uv, 'alembic', 'upgrade', 'head'], {
    cwd: directory,
    env,
    encoding: 'utf8',
  });
  if (migration.status !== 0) throw new Error(migration.stderr);
  core = spawn(
    'uv',
    [
      ...uv,
      'uvicorn',
      'prooflead.app:app_from_env',
      '--factory',
      '--no-access-log',
      '--port',
      `${port}`,
    ],
    { cwd: directory, env, stdio: 'ignore' }
  );
  url = `http://127.0.0.1:${port}`;
  for (let attempt = 0; attempt < 150; attempt++) {
    const live = await fetch(`${url}/health/live`).catch(() => null);
    if (live?.ok) return;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error('The core service did not start');
};

beforeAll(async () => {
  await startCore();
  process.env.PL_CORE_URL = url;
}, 90_000);

afterAll(async () => {
  if (core) {
    const stopped = new Promise((resolve) => core.once('exit', resolve));
    core.kill('SIGTERM');
    await stopped;
  }
  await prisma.$disconnect();
});

const views = (token: string) =>
  fetch(`${url}/v1/views`, { headers: { authorization: `Bearer ${token}` } });

it.each([Role.OWNER, Role.ADMIN, Role.MEMBER, Role.BILLING])(
  'accepts a token for the role %s',
  async (role) => {
    const token = await mintCoreToken({
      userId: 'user-1',
      accountId: 'team-1',
      role,
      staff: null,
      mfa: false,
    });
    const reply = await views(token);
    expect(reply.status).toBe(200);
    expect(await reply.json()).toEqual([]);
  }
);

it('refuses a token that somebody changed', async () => {
  const token = await mintCoreToken({
    userId: 'user-1',
    accountId: 'team-1',
    role: Role.MEMBER,
    staff: null,
    mfa: false,
  });
  const [header, payload, signature] = token.split('.');
  const claims = JSON.parse(Buffer.from(payload, 'base64url').toString());
  const changed = Buffer.from(
    JSON.stringify({ ...claims, acc: 'team-2' })
  ).toString('base64url');
  expect((await views(`${header}.${changed}.${signature}`)).status).toBe(401);
});

it('makes a view through the proxy, and hides it from another team', async () => {
  const user = await createUser();
  const [first, second] = [await createTeam(), await createTeam()];
  await addMember(first.id, user.id, Role.MEMBER);
  await addMember(second.id, user.id, Role.MEMBER);
  const cookie = await sessionCookie(user.id);
  const proxy = createProxy();
  const port = await listen(proxy);
  try {
    const created = await send(port, '/api/core/v1/views', {
      method: 'POST',
      headers: {
        cookie,
        origin: process.env.APP_URL,
        'content-type': 'application/json',
        'x-account-id': first.id,
      },
      body: JSON.stringify({ name: 'My view', filters: {}, columns: [] }),
    });
    expect(created.status).toBe(201);
    const list = async (accountId: string) =>
      JSON.parse(
        (
          await send(port, '/api/core/v1/views', {
            headers: { cookie, 'x-account-id': accountId },
          })
        ).body
      );
    expect(await list(first.id)).toHaveLength(1);
    expect(await list(second.id)).toEqual([]);
  } finally {
    await close(proxy);
  }
});

it('opens the staff routes only with a second factor and the right role', async () => {
  const operations = await createStaffWithFactor('operations');
  const support = await createStaffWithFactor('support');
  const proxy = createProxy();
  const port = await listen(proxy);
  const open = async (cookie: string) => {
    const reply = await send(port, '/api/core/v1/admin/fields', {
      headers: { cookie },
    });
    return [reply.status, JSON.parse(reply.body).error?.code];
  };
  try {
    expect(await open(await activeCookie(operations.id))).toEqual([
      200,
      undefined,
    ]);
    expect(await open(await sessionCookie(operations.id))).toEqual([
      403,
      'mfa_required',
    ]);
    expect(await open(await activeCookie(support.id))).toEqual([
      403,
      'forbidden',
    ]);
    expect(await open(await sessionCookie((await createUser()).id))).toEqual([
      403,
      'forbidden',
    ]);
  } finally {
    await close(proxy);
  }
});

it('reads data and errors with coreFetch', async () => {
  const user = await createUser();
  const team = await createTeam();
  await addMember(team.id, user.id, Role.ADMIN);
  const req = {
    headers: { 'x-account-id': team.id },
    cookies: {
      'next-auth.session-token': (await sessionCookie(user.id)).split('=')[1],
    },
  } as any;
  expect(await coreFetch<unknown[]>(req, '/v1/views')).toEqual([]);
  const missing = coreFetch(
    req,
    '/v1/views/00000000-0000-0000-0000-000000000000',
    { method: 'DELETE' }
  );
  await expect(missing).rejects.toBeInstanceOf(CoreError);
  await expect(missing).rejects.toMatchObject({
    status: 404,
    code: 'not_found',
  });
});

it('keeps the web role out of the core tables', async () => {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await client.connect();
  try {
    await expect(
      client.query('SELECT * FROM core.saved_views')
    ).rejects.toMatchObject({ code: '42501' });
  } finally {
    await client.end();
  }
});
