import http from 'node:http';
import { Role } from '@prisma/client';
import { decodeJwt } from 'jose';
import { installPathGuard } from '@/lib/core/path-guard';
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
import {
  activeCookie,
  createStaff,
  createStaffWithFactor,
} from '../staff/support';

type Seen = {
  method: string;
  url: string;
  headers: http.IncomingHttpHeaders;
  body: string;
};

const ORIGIN = 'http://web.example';
let seen: Seen[] = [];
let answer: (res: http.ServerResponse, req: http.IncomingMessage) => void;
let core: http.Server;
let proxy: http.Server;
let port: number;
let userId: string;
let teamA: string;
let teamB: string;
let cookie: string;

const ok = (res: http.ServerResponse) => {
  res.setHeader('content-type', 'application/json');
  res.end('{"ok":true}');
};

beforeAll(async () => {
  core = http.createServer((req, res) => {
    let body = '';
    req.on('data', (chunk) => (body += chunk));
    req.on('end', () => {
      seen.push({
        method: req.method as string,
        url: req.url as string,
        headers: req.headers,
        body,
      });
      answer(res, req);
    });
  });
  process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
  proxy = createProxy();
  port = await listen(proxy);
});

beforeEach(async () => {
  seen = [];
  answer = ok;
  userId = (await createUser()).id;
  teamA = (await createTeam()).id;
  teamB = (await createTeam()).id;
  await addMember(teamA, userId, Role.BILLING);
  cookie = await sessionCookie(userId);
});

afterAll(async () => {
  await close(proxy);
  await close(core);
  await prisma.$disconnect();
});

const tokenOf = (request: Seen) =>
  decodeJwt((request.headers.authorization as string).replace('Bearer ', ''));

const code = (body: string) => JSON.parse(body).error.code;

describe('who can use the proxy', () => {
  it('refuses a request without a session', async () => {
    const reply = await send(port, '/api/core/v1/views');
    expect(reply.status).toBe(401);
    expect(JSON.parse(reply.body)).toEqual({
      error: {
        code: 'unauthorized',
        message: 'Sign in to continue.',
        fields: {},
      },
    });
    expect(seen).toHaveLength(0);
  });

  it('sends the account and the role of a member', async () => {
    const reply = await send(port, '/api/core/v1/views?name=a%20b', {
      headers: { cookie, 'x-account-id': teamA },
    });
    expect(reply.status).toBe(200);
    expect(reply.body).toBe('{"ok":true}');
    expect(seen).toHaveLength(1);
    expect(seen[0].url).toBe('/v1/views?name=a%20b');
    expect(tokenOf(seen[0])).toMatchObject({
      sub: userId,
      acc: teamA,
      role: 'billing',
      staff: null,
      mfa: false,
    });
  });

  it('refuses the account of another team', async () => {
    await addMember(teamB, (await createUser()).id, Role.OWNER);
    const reply = await send(port, '/api/core/v1/views', {
      headers: { cookie, 'x-account-id': teamB },
    });
    expect(reply.status).toBe(403);
    expect(code(reply.body)).toBe('forbidden');
    expect(seen).toHaveLength(0);
  });

  it('refuses a removed member on the next request', async () => {
    const headers = { cookie, 'x-account-id': teamA };
    expect((await send(port, '/api/core/v1/views', { headers })).status).toBe(
      200
    );
    await prisma.teamMember.delete({
      where: { teamId_userId: { teamId: teamA, userId } },
    });
    expect((await send(port, '/api/core/v1/views', { headers })).status).toBe(
      403
    );
    expect(seen).toHaveLength(1);
  });

  it('sends no account and no role without the header', async () => {
    await send(port, '/api/core/v1/me', { headers: { cookie } });
    expect(tokenOf(seen[0])).toMatchObject({ acc: null, role: null });
  });

  it('refuses the session of a deleted user', async () => {
    await prisma.user.delete({ where: { id: userId } });
    const reply = await send(port, '/api/core/v1/me', { headers: { cookie } });
    expect(reply.status).toBe(401);
    expect(seen).toHaveLength(0);
  });
});

describe('staff rights', () => {
  const ADMIN = '/api/core/v1/admin/fields';
  const claims = async (path: string, headers: object) => {
    seen = [];
    expect((await send(port, path, { headers })).status).toBe(200);
    return tokenOf(seen[0]);
  };

  it('go to the admin paths only', async () => {
    const { id } = await createStaffWithFactor('operations');
    await addMember(teamA, id, Role.MEMBER);
    const headers = { cookie: await activeCookie(id), 'x-account-id': teamA };
    for (const path of [ADMIN, ADMIN + '?a=b', '/api/core/v1/admin'])
      expect(await claims(path, headers)).toMatchObject({
        sub: id,
        acc: teamA,
        role: 'member',
        staff: 'operations',
        mfa: true,
      });
    for (const path of [
      '/api/core/v1/views',
      '/api/core/v1/administrators',
      '/api/core/v1/views?next=/v1/admin/fields',
      '/api/core/v2/v1/admin/fields',
      '/api/core/v1/views/v1/admin',
    ])
      expect(await claims(path, headers)).toMatchObject({
        role: 'member',
        staff: null,
        mfa: false,
      });
  });

  it('do not need a team', async () => {
    const { id } = await createStaffWithFactor('compliance');
    expect(
      await claims(ADMIN, { cookie: await activeCookie(id) })
    ).toMatchObject({ acc: null, role: null, staff: 'compliance', mfa: true });
  });

  it('show when the second factor is missing or at its end', async () => {
    const { id } = await createStaffWithFactor('operations');
    for (const cookie of [
      await sessionCookie(id),
      await activeCookie(id, new Date(Date.now() - 1)),
      await activeCookie((await createStaff('operations')).id),
    ])
      expect(await claims(ADMIN, { cookie })).toMatchObject({
        staff: 'operations',
        mfa: false,
      });
  });

  it('change on the next request', async () => {
    const { id } = await createStaffWithFactor('operations');
    const headers = { cookie: await activeCookie(id) };
    const update = (data: object) =>
      prisma.staffMember.update({ where: { userId: id }, data });
    expect(await claims(ADMIN, headers)).toMatchObject({ staff: 'operations' });
    await update({ role: 'finance' });
    expect(await claims(ADMIN, headers)).toMatchObject({ staff: 'finance' });
    await update({ disabledAt: new Date() });
    expect(await claims(ADMIN, headers)).toMatchObject({
      staff: null,
      mfa: false,
    });
  });

  it('are not for a normal user', async () => {
    expect(await claims(ADMIN, { cookie })).toMatchObject({
      staff: null,
      mfa: false,
    });
  });
});

describe('the view as a customer', () => {
  const VIEWS = '/api/core/v1/views';
  const ask = async (cookie: string, path = VIEWS) => {
    seen = [];
    return send(port, path, { headers: { cookie, 'x-account-id': teamB } });
  };

  it('gives a read-only token without staff rights', async () => {
    for (const role of ['superadmin', 'support'] as const) {
      const { id } = await createStaffWithFactor(role);
      expect((await ask(await activeCookie(id))).status).toBe(200);
      expect(tokenOf(seen[0])).toMatchObject({
        sub: id,
        acc: teamB,
        role: 'owner',
        staff: null,
        mfa: true,
        view: true,
      });
    }
  });

  it('is not for a different role, or without the second factor', async () => {
    const finance = await createStaffWithFactor('finance');
    const support = await createStaffWithFactor('support');
    for (const cookie of [
      await activeCookie(finance.id),
      await sessionCookie(support.id),
      await activeCookie(support.id, new Date(Date.now() - 1)),
    ]) {
      expect((await ask(cookie)).status).toBe(403);
      expect(seen).toHaveLength(0);
    }
    // The staff paths need no account.
    const good = await activeCookie(support.id);
    expect((await ask(good, '/api/core/v1/admin/fields')).status).toBe(403);
    await prisma.staffMember.update({
      where: { userId: support.id },
      data: { disabledAt: new Date() },
    });
    expect((await ask(good)).status).toBe(403);
    expect(seen).toHaveLength(0);
  });

  it('does not replace the rights of a member', async () => {
    const { id } = await createStaffWithFactor('support');
    await addMember(teamB, id, Role.MEMBER);
    expect((await ask(await activeCookie(id))).status).toBe(200);
    expect(tokenOf(seen[0])).toMatchObject({ role: 'member', view: false });
  });
});

it('refuses a request without a session before it reads the body', async () => {
  const status = await new Promise((resolve, reject) => {
    const request = http.request(
      {
        host: '127.0.0.1',
        port,
        path: '/api/core/v1/views',
        method: 'POST',
        headers: { origin: ORIGIN, 'content-length': 100 },
      },
      (response) => {
        resolve(response.statusCode);
        request.destroy();
      }
    );
    request.on('error', reject);
    // The body never comes.
    request.flushHeaders();
    setTimeout(() => resolve('no answer'), 2000).unref();
  });
  expect(status).toBe(401);
});

describe('the origin check', () => {
  const change = (method: string, headers: object = {}) =>
    send(port, '/api/core/v1/views', {
      method,
      headers: { cookie, 'x-account-id': teamA, ...headers },
      body: '{}',
    });

  it.each(['POST', 'PATCH', 'PUT', 'DELETE'])(
    'refuses %s from another site',
    async (method) => {
      for (const headers of [
        {},
        { origin: 'null' },
        { origin: 'http://evil.example' },
        { origin: 'https://web.example' },
        { origin: 'http://web.example.evil.example' },
        { origin: 'http://web.example:81' },
        { referer: 'http://web.example/page' },
      ]) {
        const reply = await change(method, headers);
        expect(reply.status).toBe(403);
        expect(code(reply.body)).toBe('bad_origin');
      }
      expect(seen).toHaveLength(0);
    }
  );

  it.each(['POST', 'PATCH', 'PUT', 'DELETE'])(
    'accepts %s from this site',
    async (method) => {
      const reply = await change(method, {
        origin: ORIGIN,
        'content-type': 'application/json',
      });
      expect(reply.status).toBe(200);
      expect(seen[0]).toMatchObject({ method, body: '{}' });
      expect(seen[0].headers['content-type']).toBe('application/json');
    }
  );

  it.each(['OPTIONS', 'TRACE', 'PROPFIND'])('refuses %s', async (method) => {
    const reply = await send(port, '/api/core/v1/views', {
      method,
      headers: { cookie, origin: ORIGIN },
    });
    expect(reply.status).toBe(405);
    expect(seen).toHaveLength(0);
  });
});

describe('headers', () => {
  it('drops the private and forwarding headers of the browser', async () => {
    await send(port, '/api/core/v1/views', {
      headers: {
        cookie,
        'x-account-id': teamA,
        authorization: 'Bearer from-the-browser',
        'x-forwarded-for': '203.0.113.1',
        'x-forwarded-host': 'evil.example',
        'x-forwarded-proto': 'https',
        'x-forwarded-user': 'admin',
        forwarded: 'for=203.0.113.1',
        'x-real-ip': '203.0.113.1',
      },
    });
    const { headers } = seen[0];
    expect(headers.cookie).toBeUndefined();
    expect(headers.authorization).toMatch(/^Bearer ey/);
    expect(headers.forwarded).toBeUndefined();
    expect(headers['x-real-ip']).toBeUndefined();
    expect(
      Object.keys(headers).filter((name) => name.startsWith('x-forwarded'))
    ).toEqual([]);
  });

  it('never returns the core token', async () => {
    let token = '';
    answer = (res, req) => {
      token = (req.headers.authorization as string).replace('Bearer ', '');
      res.setHeader('authorization', `Bearer ${token}`);
      res.setHeader('x-token', token);
      res.setHeader('set-cookie', `token=${token}`);
      res.setHeader('x-request-id', 'request-1');
      ok(res);
    };
    const reply = await send(port, '/api/core/v1/views', {
      headers: { cookie, 'x-account-id': teamA },
    });
    expect(token).toMatch(/^ey/);
    expect(JSON.stringify(reply)).not.toContain(token);
    expect(reply.headers['x-request-id']).toBe('request-1');
  });

  it('keeps the status and the body of an error', async () => {
    const error = '{"error":{"code":"not_found","message":"No.","fields":{}}}';
    answer = (res) => {
      res.statusCode = 404;
      res.setHeader('content-type', 'application/json');
      res.end(error);
    };
    const reply = await send(port, '/api/core/v1/none', {
      headers: { cookie },
    });
    expect(reply.status).toBe(404);
    expect(reply.body).toBe(error);
  });

  it('returns an empty 204', async () => {
    answer = (res) => {
      res.statusCode = 204;
      res.end();
    };
    const reply = await send(port, '/api/core/v1/views/1', {
      method: 'DELETE',
      headers: { cookie, 'x-account-id': teamA, origin: ORIGIN },
    });
    expect(reply.status).toBe(204);
    expect(reply.body).toBe('');
  });
});

describe('bad paths', () => {
  it.each([
    '/api/core/v1/../admin',
    '/api/core/../secret',
    '/api/core/v1/..',
    '/api/core/v1/%2e%2e/admin',
    '/api/core/v1/.%2E/admin',
    '/api/core/v1/./views',
    '/api/core//evil.example/v1',
    '/api/core/v1//views',
    '/api/core/v1/a%2Fb',
    '/api/core/v1/a%2fb',
    '/api/core/v1/a%5cb',
    '/api/core/v1/a\\b',
    '/api/core/v1/a%252fb',
    '/api/core/v1/%00',
    '/api/core/v1/%zz',
    '/api/core/',
    '/api/core',
  ])('refuses %s', async (path) => {
    const reply = await send(port, path, { headers: { cookie } });
    expect(reply.status).toBe(400);
    expect(code(reply.body)).toBe('bad_path');
    expect(seen).toHaveLength(0);
  });

  it('accepts dots and encoded letters in a name', async () => {
    const path = '/v1/brand/public/assets/0f.svg/caf%C3%A9';
    await send(port, `/api/core${path}?next=//a/../b%2Fc`, {
      headers: { cookie },
    });
    expect(seen[0].url).toBe(`${path}?next=//a/../b%2Fc`);
  });
});

describe('a core service with a fault', () => {
  const real = () => process.env.PL_CORE_URL;

  it('gives 502 when nothing listens', async () => {
    const saved = real();
    const unused = http.createServer();
    const unusedPort = await listen(unused);
    await close(unused);
    process.env.PL_CORE_URL = `http://127.0.0.1:${unusedPort}`;
    try {
      const reply = await send(port, '/api/core/v1/views', {
        headers: { cookie },
      });
      expect(reply.status).toBe(502);
      expect(code(reply.body)).toBe('core_unavailable');
    } finally {
      process.env.PL_CORE_URL = saved;
    }
  });

  it.each([
    ['sends nothing', () => undefined],
    [
      'stops in the body',
      (res: http.ServerResponse) => {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.write('{');
      },
    ],
  ])(
    'gives 502 in less than 10 seconds when core %s',
    async (_name, silent) => {
      answer = silent;
      const start = Date.now();
      const reply = await send(port, '/api/core/v1/views', {
        headers: { cookie },
      });
      expect(reply.status).toBe(502);
      expect(code(reply.body)).toBe('core_unavailable');
      expect(Date.now() - start).toBeLessThan(10_000);
    },
    12_000
  );

  it('gives 502 for an answer of more than 5 MB', async () => {
    const megabyte = Buffer.alloc(1024 * 1024);
    answer = (res) => {
      // This answer never ends.
      const more = () => {
        while (!res.destroyed && res.write(megabyte));
        if (!res.destroyed) res.once('drain', more);
      };
      more();
    };
    const start = Date.now();
    const reply = await send(port, '/api/core/v1/views', {
      headers: { cookie },
    });
    expect(reply.status).toBe(502);
    expect(code(reply.body)).toBe('answer_too_large');
    expect(Date.now() - start).toBeLessThan(4000);
  });

  it('does not follow a redirect', async () => {
    answer = (res) => {
      res.writeHead(307, { location: 'http://evil.example/' });
      res.end();
    };
    const reply = await send(port, '/api/core/v1/views', {
      headers: { cookie },
    });
    expect(reply.status).toBe(502);
    expect(reply.headers.location).toBeUndefined();
    expect(seen).toHaveLength(1);
  });

  it('refuses a body that is too large', async () => {
    const reply = await send(port, '/api/core/v1/views', {
      method: 'POST',
      headers: { cookie, origin: ORIGIN },
      body: 'a'.repeat(2 * 1024 * 1024 + 1),
    });
    expect(reply.status).toBe(413);
    expect(code(reply.body)).toBe('too_large');
    expect(seen).toHaveLength(0);
  });
});

it('installs the path guard one time only', () => {
  const { emit } = http.Server.prototype;
  try {
    installPathGuard();
    const first = http.Server.prototype.emit;
    expect(first).not.toBe(emit);
    installPathGuard();
    expect(http.Server.prototype.emit).toBe(first);
  } finally {
    http.Server.prototype.emit = emit;
  }
});

describe('the file of an export', () => {
  const FILE = `/api/core/v1/exports/${'0'.repeat(8)}-0000-4000-8000-${'0'.repeat(12)}/file`;

  it('can be larger than another answer', async () => {
    const size = 6 * 1024 * 1024;
    answer = (res) => {
      res.setHeader('content-type', 'text/csv');
      res.setHeader('content-disposition', 'attachment; filename="a.csv"');
      res.end('x'.repeat(size));
    };
    const reply = await send(port, FILE, {
      headers: { cookie, 'x-account-id': teamA },
    });
    expect(reply.status).toBe(200);
    expect(reply.body).toHaveLength(size);
    expect(reply.headers['content-disposition']).toContain('a.csv');
    expect(tokenOf(seen[0])).toMatchObject({ acc: teamA });
  });

  it('keeps the rules of the proxy', async () => {
    expect((await send(port, FILE)).status).toBe(401);
    const headers = { cookie, 'x-account-id': teamB };
    expect((await send(port, FILE, { headers })).status).toBe(403);
    expect(seen).toHaveLength(0);
    answer = (res) => {
      res.statusCode = 404;
      res.setHeader('content-type', 'application/json');
      res.end('{"error":{"code":"not_found","message":"No.","fields":{}}}');
    };
    const reply = await send(port, FILE, {
      headers: { cookie, 'x-account-id': teamA },
    });
    expect([reply.status, code(reply.body)]).toEqual([404, 'not_found']);
  });
});

describe('an ID that only the web app knows', () => {
  const change = (method: string, path: string, headers: object) =>
    send(port, `/api/core/v1/${path}`, {
      method,
      headers: {
        origin: ORIGIN,
        'content-type': 'application/json',
        ...headers,
      },
      body: '{}',
    });

  it('must be a team', async () => {
    const { id } = await createStaffWithFactor('finance');
    const staff = { cookie: await activeCookie(id) };
    for (const path of ['admin/accounts/none', 'admin/accounts/none/credits'])
      expect((await change('POST', path, staff)).status).toBe(404);
    expect(seen).toHaveLength(0);
    const path = `admin/accounts/${teamA}/credits`;
    expect((await change('POST', path, staff)).status).toBe(200);
  });

  it('cannot hide in an encoded path', async () => {
    const { id } = await createStaffWithFactor('finance');
    const staff = { cookie: await activeCookie(id) };
    const path = 'admin/%61ccounts/none/credits';
    expect((await change('POST', path, staff)).status).toBe(404);
    expect(seen).toHaveLength(0);
  });

  it('must be a member of the team', async () => {
    const team = { cookie, 'x-account-id': teamA };
    const stranger = (await createUser()).id;
    const path = 'credits/limits/';
    expect((await change('PUT', path + stranger, team)).status).toBe(404);
    expect(seen).toHaveLength(0);
    expect((await change('PUT', path + userId, team)).status).toBe(200);
  });
});
