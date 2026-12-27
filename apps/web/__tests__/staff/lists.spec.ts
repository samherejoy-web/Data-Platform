/* The events and names of staff, and the page roles. members.spec.ts makes the superadmins. */
import type { StaffRole } from '@prisma/client';
import { areas } from '@/lib/admin/areas';
import { prisma } from '@/lib/prisma';
import { createTeam, createUser } from '../core/support';
import { activeCookie, createStaffWithFactor, staffCall } from './support';

afterAll(() => prisma.$disconnect());

const cookieOf = async (role: StaffRole) =>
  activeCookie((await createStaffWithFactor(role)).id);

const makeEvents = (actor: string, count: number, action = 'granted') =>
  prisma.staffEvent.createMany({
    data: Array.from({ length: count }, (_, i) => ({
      actor,
      action,
      target: `target-${i}`,
      after: { role: 'support', disabled: false },
    })),
  });

const read = async (cookie: string, query: Record<string, string> = {}) => {
  const reply = await staffCall('events', cookie, { query });
  expect(reply.status).toBe(200);
  return reply.json.data;
};

it('gives 50 events, the newest first, and a cursor for the rest', async () => {
  const cookie = await cookieOf('compliance');
  const { id } = await createUser();
  await makeEvents(id, 53);
  const first = await read(cookie, { actor: id });
  expect(first.rows).toHaveLength(50);
  expect(first.rows[0]).toEqual({
    id: expect.any(Number),
    at: expect.stringMatching(/Z$/),
    actor_id: id,
    action: 'granted',
    target: 'target-52',
    before: null,
    after: { role: 'support', disabled: false },
    reason: null,
  });
  const second = await read(cookie, { actor: id, cursor: first.next_cursor });
  expect(second.rows.map((row: any) => row.target)).toEqual([
    'target-2',
    'target-1',
    'target-0',
  ]);
  expect(second.next_cursor).toBeNull();
});

it('filters the events by person, action and time', async () => {
  const cookie = await cookieOf('compliance');
  const { id } = await createUser();
  await makeEvents(id, 1, 'disabled');
  await makeEvents(id, 1, 'enabled');
  await makeEvents(`command:${id}`, 1);
  const actions = async (query: Record<string, string>) =>
    (await read(cookie, query)).rows.map((row: any) => row.action);
  expect(await actions({ actor: id })).toEqual(['enabled', 'disabled']);
  expect(await actions({ actor: id, action: 'disabled' })).toEqual([
    'disabled',
  ]);
  const past = '2020-01-01T00:00:00Z';
  expect(await actions({ actor: id, to: past })).toEqual([]);
  expect(await actions({ actor: id, from: past })).toHaveLength(2);
  // All persons who used the command in the terminal.
  const { rows } = await read(cookie, { actor: 'command' });
  expect(rows.length).toBeGreaterThan(0);
  for (const row of rows) expect(row.actor_id).toMatch(/^command:/);
});

it.each([
  ['from', 'yesterday'],
  ['to', '2026'],
  ['cursor', 'x'],
  ['cursor', '0'],
  ['cursor', '99999999999'],
])('refuses %s=%s', async (name, value) => {
  const cookie = await cookieOf('compliance');
  const reply = await staffCall('events', cookie, { query: { [name]: value } });
  expect(reply.status).toBe(422);
  expect(Object.keys(reply.json.error.fields)).toEqual([name]);
});

it('gives the names of staff, without emails', async () => {
  const cookie = await cookieOf('finance');
  const { id } = await createStaffWithFactor('support');
  const reply = await staffCall('names', cookie);
  expect(reply.json.data).toContainEqual({ id, name: 'Test User' });
});

it.each([
  ['events', 'support', 403],
  ['events', 'operations', 403],
  ['events', 'finance', 403],
  ['events', 'compliance', 200],
  ['names', 'support', 403],
  ['names', 'operations', 200],
  ['names', 'finance', 200],
  ['names', 'compliance', 200],
] as const)('%s for the role %s gives %s', async (name, role, status) => {
  expect((await staffCall(name, await cookieOf(role))).status).toBe(status);
});

it.each(['support', 'operations', 'finance', 'compliance'] as const)(
  'opens only the pages of the role %s',
  async (role) => {
    const [name, value] = (await cookieOf(role)).split('=');
    const req = { headers: {}, cookies: { [name]: value } };
    for (const { href, roles } of areas) {
      const file = href.replace(/^\/admin\/?/, '') || 'index';
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const page = require(`../../pages/admin/${file}`);
      const result = await page.getServerSideProps({ req, res: {}, query: {} });
      const allowed = !roles.length || roles.includes(role);
      expect([href, 'props' in result]).toEqual([href, allowed]);
      if (!allowed) expect(result).toEqual({ notFound: true });
    }
  }
);

describe('the list of the customers', () => {
  it('finds a team by its name, its address and its ID', async () => {
    const cookie = await cookieOf('finance');
    const team = await createTeam();
    const other = await createTeam();
    for (const query of [
      { search: team.slug.toUpperCase() },
      { search: team.id },
      { id: `${team.id},none` } as Record<string, string>,
    ]) {
      const reply = await staffCall('accounts', cookie, { query });
      expect(reply.json.data).toEqual([
        {
          id: team.id,
          name: team.name,
          slug: team.slug,
          createdAt: team.createdAt.toISOString(),
        },
      ]);
    }
    const all = await staffCall('accounts', cookie, { query: {} });
    const found = all.json.data.map(({ id }: { id: string }) => id);
    expect(found).toEqual(expect.arrayContaining([team.id, other.id]));
  });

  it('is only for finance and the superadmin', async () => {
    for (const role of ['operations', 'compliance', 'support'] as const)
      expect((await staffCall('accounts', await cookieOf(role))).status).toBe(
        403
      );
  });
});
