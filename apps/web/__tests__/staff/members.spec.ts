import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { decodeJwt } from 'jose';
import { mintCoreToken } from '@/lib/core/token';
import { prisma } from '@/lib/prisma';
import { createTeam, createUser, sessionCookie } from '../core/support';
import { handleEvents } from '@/lib/dsync-events';
import { confirmDomain } from '../support';
import {
  activeCookie,
  codeNow,
  createStaff,
  createStaffWithFactor,
  newCookie,
  post,
  sessionOf,
  startSetup,
  staffCall,
  stateOf,
  wrongCode,
} from './support';

// Jest runs the test files together on one database. Only this file makes superadmins, because
// the last one is special.
let boss: Awaited<ReturnType<typeof createStaffWithFactor>>;
let cookie: string;

const others = { role: 'superadmin', disabledAt: null } as const;

beforeEach(async () => {
  boss = await createStaffWithFactor('superadmin');
  cookie = await activeCookie(boss.id);
  await prisma.staffMember.updateMany({
    where: { ...others, NOT: { userId: boss.id } },
    data: { role: 'support' },
  });
});

afterAll(() => prisma.$disconnect());

const change = (id: string, body: object, by = cookie) =>
  staffCall('members/[id]', by, { method: 'PATCH', query: { id }, body });
const reset = (id: string, body: object, by = cookie) =>
  staffCall('members/[id]/reset', by, { method: 'POST', query: { id }, body });
const memberOf = (userId: string) =>
  prisma.staffMember.findUniqueOrThrow({ where: { userId } });
const eventsOf = (target: string) =>
  prisma.staffEvent.findMany({ where: { target }, orderBy: { id: 'asc' } });
const reason = 'A new job in the company';

it('lists the staff without secrets', async () => {
  const { id, email } = await createStaffWithFactor('finance');
  const reply = await staffCall('members', cookie);
  const row = reply.json.data.find((item: any) => item.userId === id);
  expect(row).toEqual({
    userId: id,
    name: 'Test User',
    email,
    role: 'finance',
    hasSecondFactor: true,
    disabledAt: null,
  });
});

it('changes a role and records it', async () => {
  const { id } = await createStaff('support');
  const reply = await change(id, { role: 'finance', reason });
  expect(reply.status).toBe(200);
  expect((await memberOf(id)).role).toBe('finance');
  expect(await eventsOf(id)).toMatchObject([
    {
      actor: boss.id,
      action: 'role_changed',
      before: { role: 'support', disabled: false },
      after: { role: 'finance', disabled: false },
      reason,
    },
  ]);
  // The same role again changes nothing.
  expect((await change(id, { role: 'finance', reason })).status).toBe(200);
  expect(await eventsOf(id)).toHaveLength(1);
});

it('ends the second factor at a role change', async () => {
  const { id } = await createStaffWithFactor('support');
  const theirs = await activeCookie(id);
  await change(id, { role: 'finance', reason });
  expect(await stateOf(theirs)).toBe('needed');
});

it('ends the sessions when it enables a person without a second factor', async () => {
  const { id } = await createStaff('support');
  await change(id, { disabled: true, reason });
  const old = await sessionCookie(id);
  await change(id, { disabled: false, reason });
  expect(await sessionOf(old)).toBeNull();
});

it('disables and enables a person', async () => {
  const { id } = await createStaffWithFactor('support');
  const theirs = await activeCookie(id);
  expect((await change(id, { disabled: true, reason })).status).toBe(200);
  expect(await stateOf(theirs)).toBeUndefined();
  expect((await change(id, { disabled: false, reason })).status).toBe(200);
  // The login session is open, but the person needs a new code.
  expect(await stateOf(theirs)).toBe('needed');
  expect((await eventsOf(id)).map((event) => event.action)).toEqual([
    'disabled',
    'enabled',
  ]);
});

it('needs a superadmin, a reason and one valid change', async () => {
  const { id } = await createStaff('support');
  const lower = await createStaffWithFactor('operations');
  const byLower = await activeCookie(lower.id);
  const withoutCode = await sessionCookie(boss.id);
  const early = await change(id, { role: 'finance', reason }, withoutCode);
  expect(early.json.error.code).toBe('mfa_required');
  for (const by of [byLower, withoutCode]) {
    expect((await change(id, { role: 'finance', reason }, by)).status).toBe(
      403
    );
    expect((await reset(id, { reason }, by)).status).toBe(403);
  }
  for (const body of [
    { role: 'finance' },
    { role: 'finance', reason: '    a    ' },
    { role: 'owner', reason },
    { reason },
    { role: 'finance', disabled: true, reason },
  ])
    expect((await change(id, body)).status).toBe(422);
  const bad = await change(id, { role: 'owner', reason: 'a' });
  expect(Object.keys(bad.json.error.fields).sort()).toEqual(['reason', 'role']);
  expect((await reset(id, {})).status).toBe(422);
  expect((await change('nobody', { role: 'finance', reason })).status).toBe(
    404
  );
  expect((await reset('nobody', { reason })).status).toBe(404);
  expect((await memberOf(id)).role).toBe('support');
  expect(await eventsOf(id)).toEqual([]);
});

describe('the claim `sole` of the core token', () => {
  const soleOf = async (staff: 'superadmin' | 'finance' | null, mfa = true) =>
    decodeJwt(
      await mintCoreToken({
        userId: boss.id,
        accountId: null,
        role: null,
        staff,
        mfa,
      })
    ).sole;

  it('is true only for the one active superadmin', async () => {
    expect(await soleOf('superadmin')).toBe(true);
    expect(await soleOf('superadmin', false)).toBe(false);
    expect(await soleOf('finance')).toBe(false);
    expect(await soleOf(null)).toBe(false);
  });

  it('reads the count for each token', async () => {
    // A person without a second factor counts, because this person can add one.
    const { id } = await createStaff('superadmin');
    expect(await soleOf('superadmin')).toBe(false);
    await prisma.staffMember.update({
      where: { userId: id },
      data: { disabledAt: new Date() },
    });
    expect(await soleOf('superadmin')).toBe(true);
  });
});

describe('the last active superadmin', () => {
  it('stays', async () => {
    // A disabled superadmin does not count.
    const old = await createStaff('superadmin');
    await change(old.id, { disabled: true, reason });
    for (const body of [{ role: 'support' }, { disabled: true }]) {
      const reply = await change(boss.id, { ...body, reason });
      expect(reply.status).toBe(409);
      expect(reply.json.error.code).toBe('last_superadmin');
    }
    expect(await memberOf(boss.id)).toMatchObject(others);
    expect(await eventsOf(boss.id)).toEqual([]);
    // The rule is in the database.
    await expect(
      prisma.staffMember.delete({ where: { userId: boss.id } })
    ).rejects.toThrow('last_superadmin');
  });

  it.each([
    ['each person changes their own role', false],
    ['each person disables the other one', true],
  ])('stays when %s at the same time', async (_name, crossed) => {
    for (let round = 0; round < 5; round++) {
      const second = await createStaffWithFactor('superadmin');
      const cookies = [
        await activeCookie(boss.id),
        await activeCookie(second.id),
      ];
      const ids = [boss.id, second.id];
      if (crossed) ids.reverse();
      const body = crossed ? { disabled: true } : { role: 'support' };
      const replies = await Promise.all(
        ids.map((id, i) => change(id, { ...body, reason }, cookies[i]))
      );
      const statuses = replies.map((reply) => reply.status);
      // The loser of a crossed change is not staff any more.
      expect(statuses.sort()).toEqual([200, crossed ? 404 : 409]);
      const left = await prisma.staffMember.findMany({ where: others });
      expect(left).toHaveLength(1);
      if (left[0].userId !== boss.id) boss = second;
    }
  });

  it('stays when direct SQL runs at the same time', async () => {
    const second = await createStaff('superadmin');
    const results = await Promise.allSettled(
      [boss.id, second.id].map((userId) =>
        prisma.$transaction(async (tx) => {
          await tx.staffMember.update({
            where: { userId },
            data: { role: 'support' },
          });
          await new Promise((resolve) => setTimeout(resolve, 200));
        })
      )
    );
    expect(results.map(({ status }) => status).sort()).toEqual([
      'fulfilled',
      'rejected',
    ]);
    expect(await prisma.staffMember.count({ where: others })).toBe(1);
  });
});

describe('the reset of a second factor', () => {
  it('ends the sessions of the person and permits a new setup', async () => {
    const { id } = await createStaffWithFactor('support');
    const theirs = await activeCookie(id);
    expect((await reset(id, { reason })).status).toBe(200);
    expect(await sessionOf(theirs)).toBeNull();
    expect(await memberOf(id)).toMatchObject({
      totpSecretEnc: null,
      totpConfirmedAt: null,
      lastStep: null,
      recoveryHashes: [],
    });
    expect(await eventsOf(id)).toMatchObject([
      { actor: boss.id, action: 'second_factor_reset', reason },
    ]);
    const again = await sessionCookie(id);
    expect(await stateOf(again)).toBe('missing');
    const withoutPassword = await post('second-factor/start', again);
    expect(withoutPassword.status).toBe(422);
    expect((await startSetup(again)).status).toBe(200);
  });

  it('clears the lock and the wrong codes', async () => {
    const { id } = await createStaffWithFactor('support');
    await prisma.staffMember.update({
      where: { userId: id },
      data: {
        failedAt: [new Date()],
        lockedUntil: new Date(Date.now() + 60_000),
      },
    });
    await reset(id, { reason });
    expect(await memberOf(id)).toMatchObject({
      failedAt: [],
      lockedUntil: null,
    });
  });

  it('of your own account needs a new code', async () => {
    expect((await reset(boss.id, { reason })).status).toBe(422);
    const wrong = { reason, code: wrongCode(boss.secret) };
    expect((await reset(boss.id, wrong)).status).toBe(422);
    expect((await memberOf(boss.id)).failedAt).toHaveLength(1);
    expect((await memberOf(boss.id)).totpConfirmedAt).not.toBeNull();
    const good = { reason, code: codeNow(boss.secret) };
    expect((await reset(boss.id, good)).status).toBe(200);
    expect((await memberOf(boss.id)).totpConfirmedAt).toBeNull();
    expect(await sessionOf(cookie)).toBeNull();
  });

  it('wins against a code at the same time', async () => {
    for (let round = 0; round < 5; round++) {
      const user = await createStaffWithFactor('support');
      const theirs = await sessionCookie(user.id);
      const [, check] = await Promise.all([
        reset(user.id, { reason }),
        post('second-factor/check', theirs, { code: codeNow(user.secret) }),
      ]);
      if (check.status === 200)
        expect(await stateOf(newCookie(check))).toBeUndefined();
      expect(
        await prisma.staffSession.count({
          where: { session: { userId: user.id } },
        })
      ).toBe(0);
    }
  });
});

it('refuses each change of the history', async () => {
  const { id } = await createStaff('support');
  await change(id, { role: 'finance', reason });
  const [{ id: event }] = await eventsOf(id);
  await expect(
    prisma.staffEvent.update({ where: { id: event }, data: { reason: 'x' } })
  ).rejects.toThrow('cannot change');
  await expect(
    prisma.staffEvent.delete({ where: { id: event } })
  ).rejects.toThrow('cannot change');
  await expect(prisma.$executeRaw`TRUNCATE "StaffEvent"`).rejects.toThrow(
    'cannot change'
  );
  for (const table of ['"StaffMember"', '"User" CASCADE'])
    await expect(prisma.$executeRawUnsafe(`TRUNCATE ${table}`)).rejects.toThrow(
      'StaffMember cannot'
    );
  expect(await eventsOf(id)).toHaveLength(1);
});

it('a directory of a customer cannot delete the account of staff', async () => {
  const team = await createTeam();
  const domain = `${team.id}.example`;
  await confirmDomain(team.id, domain);
  const event = (name: string, email: string) =>
    handleEvents({
      event: name,
      tenant: team.id,
      data: { email, first_name: 'A', last_name: 'B' },
    } as any);
  const email = `ada@${domain}`;
  await event('user.created', email);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  await prisma.staffMember.create({
    data: { userId: user.id, role: 'support' },
  });
  await event('user.deleted', email);
  expect(await prisma.user.count({ where: { email } })).toBe(1);
  expect(await prisma.teamMember.count({ where: { userId: user.id } })).toBe(0);
});

describe('npm run staff:grant', () => {
  const grant = (...args: string[]) => grantAs('Test Operator', ...args);
  const grantAs = (operator: string, ...args: string[]) => {
    const run = spawnSync(
      'node',
      [path.join(__dirname, '../../scripts/staff-grant.mts'), ...args],
      { encoding: 'utf8', env: { ...process.env, STAFF_NAME: operator } }
    );
    return { status: run.status, text: run.stdout + run.stderr };
  };
  const confirmedUser = async () =>
    prisma.user.update({
      where: { id: (await createUser()).id },
      data: { emailVerified: new Date() },
    });

  it('makes a superadmin, changes a role and records both', async () => {
    const user = await confirmedUser();
    const made = grant(user.email.toUpperCase(), 'superadmin');
    expect(made).toMatchObject({ status: 0 });
    expect(await memberOf(user.id)).toMatchObject(others);
    expect(grant(user.email, 'finance').status).toBe(0);
    // Nothing changes, so there is no new event.
    expect(grant(user.email, 'finance').status).toBe(0);
    expect(await eventsOf(user.id)).toMatchObject([
      {
        actor: 'command:Test Operator',
        action: 'granted',
        before: null,
        after: { role: 'superadmin', disabled: false },
      },
      {
        action: 'granted',
        before: { role: 'superadmin', disabled: false },
        after: { role: 'finance', disabled: false },
      },
    ]);
  });

  it('ends the sessions from before the grant', async () => {
    const user = await confirmedUser();
    const old = await sessionCookie(user.id);
    expect(grant(user.email, 'support').status).toBe(0);
    expect(await sessionOf(old)).toBeNull();
    // Nobody with the old cookie can make the second factor.
    expect((await startSetup(old)).status).toBe(404);
    const before = await sessionCookie(user.id);
    expect(grant(user.email, 'finance').status).toBe(0);
    expect(await sessionOf(before)).toBeNull();
  });

  it('ends the old sessions also when the role stays the same', async () => {
    const user = await confirmedUser();
    expect(grant(user.email, 'support').status).toBe(0);
    const old = await sessionCookie(user.id);
    expect(grant(user.email, 'support').status).toBe(0);
    expect(await sessionOf(old)).toBeNull();
    // With a second factor, the same role again changes nothing.
    await prisma.staffMember.update({
      where: { userId: user.id },
      data: { totpConfirmedAt: new Date() },
    });
    const active = await activeCookie(user.id);
    expect(grant(user.email, 'support').status).toBe(0);
    expect((await sessionOf(active))!.staffSession).not.toBeNull();
  });

  it('keeps the login of a person with a second factor', async () => {
    const { id, email } = await createStaffWithFactor('support');
    await prisma.user.update({
      where: { id },
      data: { emailVerified: new Date() },
    });
    const theirs = await activeCookie(id);
    expect(grant(email, 'finance').status).toBe(0);
    expect(await stateOf(theirs)).toBe('needed');
  });

  it('needs the name of the operator', async () => {
    const user = await confirmedUser();
    const { status, text } = grantAs(' ', user.email, 'support');
    expect(status).toBe(1);
    expect(text).toContain('STAFF_NAME');
    expect(await eventsOf(user.id)).toEqual([]);
  });

  it('enables a disabled person, without the old second-factor session', async () => {
    const user = await confirmedUser();
    await prisma.staffMember.create({
      data: {
        userId: user.id,
        role: 'support',
        disabledAt: new Date(),
        totpConfirmedAt: new Date(),
      },
    });
    const theirs = await activeCookie(user.id);
    expect(grant(user.email, 'support').status).toBe(0);
    expect((await memberOf(user.id)).disabledAt).toBeNull();
    expect((await sessionOf(theirs))!.staffSession).toBeNull();
  });

  it('refuses a wrong role, an unknown person and an open email', async () => {
    const user = await createUser();
    const cases = [
      [user.email, 'owner'],
      [user.email],
      [],
      ['nobody@company.example', 'support'],
      // Without the confirmation, the account can be from a stranger.
      [user.email, 'support'],
    ];
    for (const args of cases) {
      const { status, text } = grant(...args);
      expect(status).toBe(1);
      expect(text).not.toContain('    at ');
      for (const secret of [
        process.env.DATABASE_URL as string,
        new URL(process.env.DATABASE_URL as string).password,
      ])
        expect(text).not.toContain(secret);
    }
    expect(await prisma.staffMember.count({ where: { userId: user.id } })).toBe(
      0
    );
  });

  it('keeps the last superadmin', async () => {
    await prisma.user.update({
      where: { id: boss.id },
      data: { emailVerified: new Date() },
    });
    const { status, text } = grant(boss.email, 'support');
    expect(status).toBe(1);
    expect(text).toContain('last active superadmin');
    expect((await memberOf(boss.id)).role).toBe('superadmin');
  });
});
