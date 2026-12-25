import { PrismaClient } from '@prisma/client';
import signOut from 'pages/api/auth/custom-signout';
import password from 'pages/api/password';
import { hashPassword } from '@/lib/auth';
import { prisma } from '@/lib/prisma';
import { sessionCookie } from '../core/support';
import { call } from '../support';
import {
  PASSWORD,
  activeCookie,
  codeNow,
  createStaff,
  createStaffWithFactor,
  newCookie,
  post,
  sessionOf,
  startSetup,
  stateOf,
  totp,
  wrongCode,
} from './support';

const CONFIRM = 'second-factor/confirm';
const CHECK = 'second-factor/check';

afterAll(() => prisma.$disconnect());

const memberOf = (userId: string) =>
  prisma.staffMember.findUniqueOrThrow({ where: { userId } });

const fromBase32 = (text: string) => {
  const bits = Array.from(text, (letter) =>
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
      .indexOf(letter)
      .toString(2)
      .padStart(5, '0')
  ).join('');
  return Buffer.from(
    (bits.match(/.{8}/g) ?? []).map((byte) => parseInt(byte, 2))
  );
};

const HOURS = 60 * 60 * 1000;

describe('the setup', () => {
  it('starts, confirms, and gives the recovery codes one time', async () => {
    const user = await createStaff('support');
    const cookie = await sessionCookie(user.id);
    const started = await startSetup(cookie);
    expect(started.status).toBe(200);
    expect(started.headers['cache-control']).toBe('no-store');
    const { secret: text, qr } = started.json.data;
    expect(qr).toMatch(/^<svg /);
    const secret = fromBase32(text);

    // The database has neither the secret nor its bytes.
    const pending = await memberOf(user.id);
    expect(pending.totpConfirmedAt).toBeNull();
    expect(pending.totpSecretEnc).not.toContain(text);
    expect(
      totp().decryptSecret(pending.totpSecretEnc as string, user.id)
    ).toEqual(secret);
    expect(await stateOf(cookie)).toBe('missing');

    const code = codeNow(secret);
    const reply = await post(CONFIRM, cookie, { code });
    expect(reply.status).toBe(200);
    expect(reply.headers['cache-control']).toBe('no-store');
    const { recoveryCodes } = reply.json.data;
    expect(new Set(recoveryCodes).size).toBe(10);
    const active = newCookie(reply);
    expect(await stateOf(active)).toBe('active');

    const row = JSON.stringify(await memberOf(user.id));
    for (const item of recoveryCodes) {
      expect(item).toMatch(/^([a-z2-7]{4}-){3}[a-z2-7]{4}$/);
      expect(row).not.toContain(item);
      expect(row).not.toContain(item.replace(/-/g, ''));
    }
    const events = await prisma.staffEvent.findMany({
      where: { target: user.id },
    });
    expect(events).toMatchObject([
      { actor: user.id, action: 'second_factor_set' },
    ]);
    for (const hidden of [text, code, ...recoveryCodes])
      expect(JSON.stringify(events)).not.toContain(hidden);

    // The code of the setup does not open a second session.
    const other = await sessionCookie(user.id);
    expect((await post(CHECK, other, { code })).status).toBe(422);
  });

  it('refuses a wrong code, and a code of an older secret', async () => {
    const { id } = await createStaff('support');
    const cookie = await sessionCookie(id);
    expect((await post(CONFIRM, cookie, { code: '123456' })).status).toBe(409);
    const first = fromBase32((await startSetup(cookie)).json.data.secret);
    const second = fromBase32((await startSetup(cookie)).json.data.secret);
    for (const code of [wrongCode(second), codeNow(first)]) {
      const reply = await post(CONFIRM, cookie, { code });
      expect(reply.status).toBe(422);
      expect(reply.json.error.fields.code).toBeTruthy();
    }
    expect((await memberOf(id)).totpConfirmedAt).toBeNull();
    expect(
      (await post(CONFIRM, cookie, { code: codeNow(second) })).status
    ).toBe(200);
  });

  it('needs the password of the account', async () => {
    const { id } = await createStaff('support');
    const cookie = await sessionCookie(id);
    const wrong = await startSetup(cookie, 'not-this-one');
    expect(wrong.status).toBe(400);
    expect(wrong.json.error.code).toBe('wrong_password');
    const missing = await post('second-factor/start', cookie);
    expect(missing.status).toBe(422);
    expect(missing.json.error.fields.password).toBeTruthy();
    expect((await memberOf(id)).totpSecretEnc).toBeNull();

    await prisma.user.update({ where: { id }, data: { password: null } });
    const none = await startSetup(cookie);
    expect(none.status).toBe(409);
    expect(none.json.error.message).toContain('Forgot your password?');
    expect((await memberOf(id)).totpSecretEnc).toBeNull();
  });

  it('counts the wrong passwords', async () => {
    const cookie = await sessionCookie((await createStaff('support')).id);
    for (let i = 0; i < 10; i++)
      expect((await startSetup(cookie, 'not-this-one')).status).toBe(400);
    expect((await startSetup(cookie)).status).toBe(429);
  });

  it('refuses the old password after a change during the check', async () => {
    const { id } = await createStaff('support');
    const cookie = await sessionCookie(id);
    const hash = await hashPassword('the-new-password');
    let reply: ReturnType<typeof startSetup> | undefined;
    await prisma.$transaction(
      async (tx) => {
        await tx.user.update({ where: { id }, data: { password: hash } });
        reply = startSetup(cookie);
        await new Promise((resolve) => setTimeout(resolve, 2500));
      },
      { timeout: 10_000 }
    );
    expect((await reply!).status).toBe(400);
    expect((await memberOf(id)).totpSecretEnc).toBeNull();
  });

  it('cannot replace a second factor', async () => {
    const user = await createStaffWithFactor('support');
    const { totpSecretEnc } = await memberOf(user.id);
    for (const cookie of [
      await sessionCookie(user.id),
      await activeCookie(user.id),
    ]) {
      expect((await startSetup(cookie)).status).toBe(409);
      expect(
        (await post(CONFIRM, cookie, { code: codeNow(user.secret) })).status
      ).toBe(409);
    }
    expect((await memberOf(user.id)).totpSecretEnc).toBe(totpSecretEnc);
  });

  it('confirms one time when two requests come together', async () => {
    const { id } = await createStaff('support');
    const cookies = [await sessionCookie(id), await sessionCookie(id)];
    const secret = fromBase32((await startSetup(cookies[0])).json.data.secret);
    const replies = await Promise.all(
      cookies.map((cookie) => post(CONFIRM, cookie, { code: codeNow(secret) }))
    );
    expect(replies.map((reply) => reply.status).sort()).toEqual([200, 409]);
    expect(
      await prisma.staffEvent.count({
        where: { target: id, action: 'second_factor_set' },
      })
    ).toBe(1);
  });
});

describe('the check of a code', () => {
  it('opens the second factor for 12 hours, with a new session token', async () => {
    const user = await createStaffWithFactor('support');
    const old = await sessionCookie(user.id);
    const before = Date.now();
    const reply = await post(CHECK, old, { code: codeNow(user.secret) });
    expect(reply.status).toBe(200);
    const cookie = newCookie(reply);
    expect(await stateOf(cookie)).toBe('active');
    // A copy of the cookie from before the check has no value now.
    expect(await stateOf(old)).toBeUndefined();
    const until = (await sessionOf(cookie))!.staffSession!.expiresAt;
    expect(Math.abs(+until - before - 12 * HOURS)).toBeLessThan(10_000);
    // Another login session of this person does not get it.
    expect(await stateOf(await sessionCookie(user.id))).toBe('needed');
  });

  it('accepts a code one time only', async () => {
    const user = await createStaffWithFactor('support');
    const code = codeNow(user.secret);
    const check = async (value: string) =>
      (await post(CHECK, await sessionCookie(user.id), { code: value })).status;
    expect(await check(code)).toBe(200);
    expect(await check(code)).toBe(422);
    // The clock of the phone can be one step early.
    expect(await check(codeNow(user.secret, 1))).toBe(200);
    // After a newer code, an older code fails also.
    expect(await check(codeNow(user.secret))).toBe(422);
  });

  it('accepts a code one time when many requests come together', async () => {
    const user = await createStaffWithFactor('support');
    const code = codeNow(user.secret);
    const cookies = await Promise.all(
      [1, 2, 3, 4].map(() => sessionCookie(user.id))
    );
    const replies = await Promise.all(
      cookies.map((cookie) => post(CHECK, cookie, { code }))
    );
    expect(replies.map((reply) => reply.status).sort()).toEqual([
      200, 422, 422, 422,
    ]);
  });

  it('gives the same answer for a wrong code and a used code', async () => {
    const user = await createStaffWithFactor('support');
    const code = codeNow(user.secret);
    await post(CHECK, await sessionCookie(user.id), { code });
    const cookie = await sessionCookie(user.id);
    const used = await post(CHECK, cookie, { code });
    const wrong = await post(CHECK, cookie, { code: wrongCode(user.secret) });
    const recovery = await post(CHECK, cookie, { code: 'aaaa-aaaa-aaaa-aaaa' });
    expect(used.body).toBe(wrong.body);
    expect(recovery.body).toBe(wrong.body);
  });

  it('refuses a body without a code', async () => {
    const cookie = await sessionCookie(
      (await createStaffWithFactor('support')).id
    );
    for (const body of [{}, { code: 5 }, { code: 'a'.repeat(100) }]) {
      const reply = await post(CHECK, cookie, body);
      expect(reply.status).toBe(422);
      expect(reply.json.error.code).toBe('validation_error');
    }
  });

  it('writes no code and no secret to the log', async () => {
    const logs = (['log', 'warn', 'error'] as const).map((name) =>
      jest.spyOn(console, name).mockImplementation()
    );
    const user = await createStaffWithFactor('support');
    const cookie = await sessionCookie(user.id);
    await prisma.staffMember.update({
      where: { userId: user.id },
      data: { totpSecretEnc: 'broken' },
    });
    const code = codeNow(user.secret);
    const reply = await post(CHECK, cookie, { code });
    expect(reply.status).toBe(500);
    const text = JSON.stringify(logs.map((log) => log.mock.calls));
    logs.forEach((log) => log.mockRestore());
    expect(text).toContain('api fault');
    for (const hidden of [code, 'broken', user.id, user.email])
      expect(text + reply.body).not.toContain(hidden);
  });
});

describe('the lock', () => {
  const minutesAgo = (minutes: number) =>
    new Date(Date.now() - minutes * 60_000);

  it('refuses each code for 15 minutes after five wrong codes', async () => {
    const user = await createStaffWithFactor('support');
    const cookie = await sessionCookie(user.id);
    // Wrong codes of both kinds count together.
    for (const code of ['aaaa-aaaa-aaaa-aaaa', ...Array(4).fill('')])
      expect(
        (await post(CHECK, cookie, { code: code || wrongCode(user.secret) }))
          .status
      ).toBe(422);
    const code = codeNow(user.secret);
    const reply = await post(CHECK, cookie, { code });
    expect(reply.status).toBe(429);
    const wait = Number(reply.headers['retry-after']);
    expect(wait).toBeGreaterThan(14 * 60);
    expect(wait).toBeLessThanOrEqual(15 * 60);
    // A different login session has the same lock.
    expect((await post(CHECK, await sessionCookie(user.id), { code })).status)
      // prettier-ignore
      .toBe(429);

    await prisma.staffMember.update({
      where: { userId: user.id },
      data: { lockedUntil: minutesAgo(0) },
    });
    expect(
      (await post(CHECK, cookie, { code: codeNow(user.secret) })).status
    ).toBe(200);
  });

  it('counts only the last 15 minutes', async () => {
    const user = await createStaffWithFactor('support');
    const cookie = await sessionCookie(user.id);
    const fail = async (ages: number[]) => {
      await prisma.staffMember.update({
        where: { userId: user.id },
        data: { failedAt: ages.map(minutesAgo), lockedUntil: null },
      });
      await post(CHECK, cookie, { code: wrongCode(user.secret) });
      return Boolean((await memberOf(user.id)).lockedUntil);
    };
    expect(await fail([16, 14, 13, 12])).toBe(false);
    expect(await fail([14, 13, 12, 11])).toBe(true);
  });

  it('a good code does not give new tries', async () => {
    const user = await createStaffWithFactor('support');
    let cookie = await sessionCookie(user.id);
    const wrong = () => post(CHECK, cookie, { code: wrongCode(user.secret) });
    for (let i = 0; i < 4; i++) await wrong();
    cookie = newCookie(
      await post(CHECK, cookie, { code: codeNow(user.secret) })
    );
    expect((await wrong()).status).toBe(422);
    expect((await wrong()).status).toBe(429);
  });

  it('gives five tries to ten requests at the same time', async () => {
    const user = await createStaffWithFactor('support');
    const cookies = await Promise.all(
      Array.from({ length: 10 }, () => sessionCookie(user.id))
    );
    const replies = await Promise.all(
      cookies.map((cookie) =>
        post(CHECK, cookie, { code: wrongCode(user.secret) })
      )
    );
    const count = (status: number) =>
      replies.filter((reply) => reply.status === status).length;
    expect([count(422), count(429)]).toEqual([5, 5]);
  });

  it('also stops the codes of a setup', async () => {
    const { id } = await createStaff('support');
    const cookie = await sessionCookie(id);
    const start = async () =>
      fromBase32((await startSetup(cookie)).json.data.secret);
    let secret = await start();
    for (let i = 0; i < 5; i++)
      await post(CONFIRM, cookie, { code: wrongCode(secret) });
    // A new start does not remove the lock.
    secret = await start();
    expect(
      (await post(CONFIRM, cookie, { code: codeNow(secret) })).status
    ).toBe(429);
  });
});

describe('recovery codes', () => {
  const withCodes = async () => {
    const user = await createStaffWithFactor('support');
    const codes = totp().newRecoveryCodes();
    await prisma.staffMember.update({
      where: { userId: user.id },
      data: { recoveryHashes: codes.map(totp().hashRecoveryCode) },
    });
    return { user, codes };
  };

  it('work one time', async () => {
    const { user, codes } = await withCodes();
    const check = async (code: string) =>
      post(CHECK, await sessionCookie(user.id), { code });
    const reply = await check(codes[0]);
    expect(reply.status).toBe(200);
    expect(await stateOf(newCookie(reply))).toBe('active');
    expect((await check(codes[0])).status).toBe(422);
    // The form does not matter.
    const typed = ` ${codes[1].toUpperCase().replace(/-/g, ' ')} `;
    expect((await check(typed)).status).toBe(200);
    expect((await memberOf(user.id)).recoveryHashes).toHaveLength(8);
    expect(
      await prisma.staffEvent.count({
        where: { target: user.id, action: 'recovery_code_used' },
      })
    ).toBe(2);
  });

  it('work without the key of the secrets', async () => {
    const { user, codes } = await withCodes();
    await prisma.staffMember.update({
      where: { userId: user.id },
      data: { totpSecretEnc: 'broken' },
    });
    const cookie = await sessionCookie(user.id);
    expect((await post(CHECK, cookie, { code: codes[0] })).status).toBe(200);
  });

  it('work one time when two requests come together', async () => {
    const { user, codes } = await withCodes();
    const cookies = [
      await sessionCookie(user.id),
      await sessionCookie(user.id),
    ];
    const replies = await Promise.all(
      cookies.map((cookie) => post(CHECK, cookie, { code: codes[0] }))
    );
    expect(replies.map((reply) => reply.status).sort()).toEqual([200, 422]);
  });
});

describe('the end of the second factor', () => {
  it('comes with the sign-out', async () => {
    const { id } = await createStaffWithFactor('support');
    const cookie = await activeCookie(id);
    const { id: sessionId } = (await sessionOf(cookie))!;
    expect((await call(signOut, { method: 'POST', cookie })).status).toBe(200);
    expect(await prisma.staffSession.count({ where: { sessionId } })).toBe(0);
  });

  it('comes with a password change, also for the session that stays', async () => {
    const { id } = await createStaffWithFactor('support');
    const cookie = await activeCookie(id);
    const other = await activeCookie(id);
    const reply = await call(password, {
      method: 'PUT',
      cookie,
      body: {
        currentPassword: PASSWORD,
        newPassword: 'the-new-password',
      },
    });
    expect(reply.status).toBe(200);
    expect(await stateOf(cookie)).toBe('needed');
    expect(await stateOf(other)).toBeUndefined();
  });

  it('comes with disabledAt', async () => {
    const { id } = await createStaffWithFactor('support');
    const cookie = await activeCookie(id);
    await prisma.staffMember.update({
      where: { userId: id },
      data: { disabledAt: new Date() },
    });
    expect(await stateOf(cookie)).toBeUndefined();
  });
});

it('a session that ended during the check gets nothing', async () => {
  const user = await createStaffWithFactor('support');
  const cookie = await sessionCookie(user.id);
  let reply: ReturnType<typeof post> | undefined;
  await prisma.$transaction(async (tx) => {
    // The check waits for this row, and the session ends in that time.
    await tx.$queryRaw`SELECT 1 FROM "User" WHERE "id" = ${user.id} FOR UPDATE`;
    reply = post(CHECK, cookie, { code: codeNow(user.secret) });
    await new Promise((resolve) => setTimeout(resolve, 1000));
    await tx.session.deleteMany({ where: { userId: user.id } });
  });
  expect((await reply!).status).toBe(401);
  expect((await memberOf(user.id)).lastStep).toBeNull();
});

describe('the clock of the database', () => {
  // The clock of the web server is one day late.
  const withLateServer = async <T>(work: () => Promise<T>) => {
    jest.useFakeTimers({
      now: Date.now() - 24 * HOURS,
      // Only the date is not real.
      doNotFake: [
        'hrtime',
        'nextTick',
        'performance',
        'queueMicrotask',
        'setImmediate',
        'clearImmediate',
        'setInterval',
        'clearInterval',
        'setTimeout',
        'clearTimeout',
      ],
    });
    try {
      return await work();
    } finally {
      jest.useRealTimers();
    }
  };

  it('gives the time step and the 12 hours', async () => {
    const user = await createStaffWithFactor('support');
    const cookie = await sessionCookie(user.id);
    const code = codeNow(user.secret);
    const reply = await withLateServer(() => post(CHECK, cookie, { code }));
    expect(reply.status).toBe(200);
    const active = newCookie(reply);
    const until = (await sessionOf(active))!.staffSession!.expiresAt;
    expect(Math.abs(+until - Date.now() - 12 * HOURS)).toBeLessThan(10_000);
    // An old row ends, although the server thinks that it is good.
    const old = await activeCookie(user.id, new Date(Date.now() - 1000));
    expect(await withLateServer(() => stateOf(old))).toBe('needed');
  });

  it('gives the lock', async () => {
    const user = await createStaffWithFactor('support');
    const cookie = await sessionCookie(user.id);
    const code = wrongCode(user.secret);
    await withLateServer(async () => {
      for (let i = 0; i < 5; i++) await post(CHECK, cookie, { code });
    });
    const { lockedUntil } = await memberOf(user.id);
    expect(Math.abs(+lockedUntil! - Date.now() - 0.25 * HOURS)).toBeLessThan(
      10_000
    );
  });

  it('gives the time of the history', async () => {
    const { id } = await createStaff('support');
    const client = new PrismaClient({
      log: [{ emit: 'event', level: 'query' }],
    });
    const inserts: string[] = [];
    client.$on('query', ({ query }) => {
      if (query.startsWith('INSERT')) inserts.push(query);
    });
    const { at } = await client.staffEvent.create({
      data: { actor: id, action: 'test', target: id },
    });
    await client.$disconnect();
    expect(Math.abs(+at - Date.now())).toBeLessThan(10_000);
    // Prisma must not send a time of its own.
    expect(inserts).toHaveLength(1);
    expect(inserts[0].split('RETURNING')[0]).not.toContain('"at"');
  });
});
