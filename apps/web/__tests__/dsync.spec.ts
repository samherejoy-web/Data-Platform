import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import * as directoryRoute from 'pages/api/teams/[slug]/dsync/[directoryId]';
import * as directoriesRoute from 'pages/api/teams/[slug]/dsync/index';
import * as scim from 'pages/api/scim/v2.0/[...directory]';
import { CoreError } from '@/lib/core/client';
import { stopConnections } from '@/lib/core/connections';
import env from '@/lib/env';
import jackson from '@/lib/jackson';
import { prisma } from '@/lib/prisma';
import {
  addMember,
  createTeam,
  createUser,
  sessionCookie,
} from './core/support';
import { call, confirmDomain } from './support';

// connections.spec.ts has the tests of this call.
jest.mock('@/lib/core/connections', () => ({ stopConnections: jest.fn() }));

type Team = { id: string; slug: string; domain: string; cookie: string };
type Directory = { id: string; scim: { secret: string } };

const makeTeam = async (): Promise<Team> => {
  const team = await createTeam();
  const domain = `${randomUUID()}.example`;
  await confirmDomain(team.id, domain);
  const admin = await createUser();
  await addMember(team.id, admin.id, Role.ADMIN);
  return {
    id: team.id,
    slug: team.slug,
    domain,
    cookie: await sessionCookie(admin.id),
  };
};

const makeDirectory = async (team: Team, body: object = {}) => {
  const reply = await call(directoriesRoute, {
    method: 'POST',
    cookie: team.cookie,
    query: { slug: team.slug },
    body: { name: 'Directory', type: 'okta-scim-v2', ...body },
  });
  expect(reply.status).toBe(201);
  return reply.json.data as Directory;
};

const provision = async (
  directory: Directory,
  method: string,
  user: { email: string; active?: boolean; name?: string },
  id?: string
) =>
  call(scim, {
    method,
    query: { directory: [directory.id, 'Users', ...(id ? [id] : [])] },
    headers: {
      authorization: `Bearer ${directory.scim.secret}`,
      'content-type': 'application/scim+json',
    },
    body: {
      schemas: ['urn:ietf:params:scim:schemas:core:2.0:User'],
      userName: user.email,
      name: { givenName: user.name ?? 'New', familyName: 'Name' },
      emails: [{ primary: true, value: user.email, type: 'work' }],
      active: user.active ?? true,
    },
  });

const memberOf = (teamId: string, email: string) =>
  prisma.teamMember.findFirst({ where: { teamId, user: { email } } });

let ours: Team;
let directory: Directory;

beforeEach(async () => {
  ours = await makeTeam();
  directory = await makeDirectory(ours);
});

afterAll(async () => {
  await prisma.$disconnect();
});

it('adds, removes and adds again a user of the domain', async () => {
  const email = `new@${ours.domain}`;
  const made = await provision(directory, 'POST', { email });
  expect(made.status).toBe(201);
  expect((await memberOf(ours.id, email))?.role).toBe('MEMBER');
  const { id } = made.json;
  await provision(directory, 'PUT', { email, active: false }, id);
  expect(await memberOf(ours.id, email)).toBeNull();
  await provision(directory, 'PUT', { email, active: true }, id);
  expect((await memberOf(ours.id, email))?.role).toBe('MEMBER');
});

it('removes a user who got a new email in the directory', async () => {
  const [before, after] = [`old@${ours.domain}`, `new@${ours.domain}`];
  const { id } = (await provision(directory, 'POST', { email: before })).json;
  await provision(directory, 'PUT', { email: after }, id);
  // The person stays one member, and gets no second account.
  expect(await memberOf(ours.id, before)).not.toBeNull();
  expect(await memberOf(ours.id, after)).toBeNull();
  await provision(directory, 'PUT', { email: after, active: false }, id);
  expect(await memberOf(ours.id, before)).toBeNull();
  expect(await prisma.teamMember.count({ where: { teamId: ours.id } })).toBe(1);
});

it('ignores a user of a domain that the team does not own', async () => {
  const victim = await createUser();
  const made = await provision(directory, 'POST', {
    email: victim.email,
    name: 'Changed',
  });
  expect(await memberOf(ours.id, victim.email)).toBeNull();
  await provision(
    directory,
    'PUT',
    { email: victim.email, active: false },
    made.json.id
  );
  const user = await prisma.user.findUnique({ where: { id: victim.id } });
  expect(user?.name).toBe('Test User');
});

it('does not change the role or the profile of an existing member', async () => {
  const email = `boss@${ours.domain}`;
  const boss = await prisma.user.create({ data: { name: 'Boss', email } });
  await addMember(ours.id, boss.id, Role.OWNER);
  const made = await provision(directory, 'POST', { email, name: 'Changed' });
  await provision(directory, 'PUT', { email, name: 'Again' }, made.json.id);
  expect((await memberOf(ours.id, email))?.role).toBe('OWNER');
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  expect(user.name).toBe('Boss');
});

it('does not remove the last owner', async () => {
  const email = `boss@${ours.domain}`;
  const boss = await prisma.user.create({ data: { name: 'Boss', email } });
  await addMember(ours.id, boss.id, Role.OWNER);
  const made = await provision(directory, 'POST', { email });
  await provision(directory, 'PUT', { email, active: false }, made.json.id);
  expect((await memberOf(ours.id, email))?.role).toBe('OWNER');
});

it.each(['PUT', 'DELETE'])(
  'a failed %s gives an error, and the directory can send it again',
  async (method) => {
    const email = `admin@${ours.domain}`;
    const made = await provision(directory, 'POST', { email });
    await prisma.teamMember.updateMany({
      where: { teamId: ours.id, user: { email } },
      data: { role: Role.ADMIN },
    });
    const leave = () =>
      provision(directory, method, { email, active: false }, made.json.id);
    jest
      .mocked(stopConnections)
      .mockRejectedValueOnce(new CoreError(502, 'core_unavailable', 'Down'));
    expect((await leave()).status).toBe(502);
    expect(await memberOf(ours.id, email)).not.toBeNull();
    expect((await leave()).status).toBe(200);
    expect(await memberOf(ours.id, email)).toBeNull();
    expect(await prisma.user.count({ where: { email } })).toBe(0);
  }
);

it('does not delete a user of the domain who is not in the team', async () => {
  const email = `other@${ours.domain}`;
  const made = await provision(directory, 'POST', { email });
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  await prisma.teamMember.deleteMany({ where: { userId: user.id } });
  await provision(directory, 'DELETE', { email }, made.json.id);
  expect(await prisma.user.count({ where: { email } })).toBe(1);
});

it('takes the directory from the URL, not from the body', async () => {
  const other = await makeTeam();
  const theirs = await makeDirectory(other);
  await call(directoryRoute, {
    method: 'PATCH',
    cookie: ours.cookie,
    query: { slug: ours.slug, directoryId: directory.id },
    body: { directoryId: theirs.id, deactivated: true, name: 'Changed' },
  });
  const { directorySync } = await jackson();
  const saved = await directorySync.directories.get(theirs.id);
  expect(saved.data?.name).toBe('Directory');
  const own = await directorySync.directories.get(directory.id);
  expect(own.data?.name).toBe('Changed');
});

it('passes only known fields', async () => {
  await call(directoryRoute, {
    method: 'PATCH',
    cookie: ours.cookie,
    query: { slug: ours.slug, directoryId: directory.id },
    body: {
      webhook: { endpoint: 'http://evil.example', secret: 'x' },
      webhook_url: 'http://evil.example',
      log_webhook_events: true,
      name: 'Changed',
    },
  });
  const { directorySync } = await jackson();
  const saved = await directorySync.directories.get(directory.id);
  expect(saved.data?.name).toBe('Changed');
  expect(JSON.stringify(saved)).not.toContain('evil');
  const made = await makeDirectory(ours, {
    webhook_url: 'http://evil.example',
    product: 'other',
  });
  expect(JSON.stringify(made)).not.toContain('evil');
});

it('gives 404 for the directory of another team', async () => {
  const other = await makeTeam();
  const theirs = await makeDirectory(other);
  for (const method of ['GET', 'PATCH', 'DELETE']) {
    const reply = await call(directoryRoute, {
      method,
      cookie: ours.cookie,
      query: { slug: ours.slug, directoryId: theirs.id },
      ...(method === 'PATCH' && { body: {} }),
    });
    expect(reply.status).toBe(404);
  }
});

it('stops when directory sync is off', async () => {
  env.teamFeatures.dsync = false;
  const { directorySync } = await jackson();
  const handle = jest.spyOn(directorySync.requests, 'handle');
  try {
    const reply = await provision(directory, 'POST', {
      email: `late@${ours.domain}`,
    });
    expect(reply.status).toBe(404);
    expect(handle).not.toHaveBeenCalled();
  } finally {
    env.teamFeatures.dsync = true;
    handle.mockRestore();
  }
});
