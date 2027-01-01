/* A person leaves a team, or a team goes away: the core service must stop the assistants. */
import http from 'node:http';
import { Role } from '@prisma/client';
import { decodeJwt } from 'jose';
import { changeTeamMember, deleteTeam } from 'models/team';
import { prisma } from '@/lib/prisma';
import {
  addMember,
  close,
  createTeam,
  createUser,
  listen,
} from './core/support';

let seen: { url?: string; claims: any; body: any }[] = [];
let status = 204;
const saved = process.env.PL_CORE_URL;
const core = http.createServer(async (req, res) => {
  let text = '';
  for await (const chunk of req) text += chunk;
  seen.push({
    url: req.url,
    claims: decodeJwt(req.headers.authorization!.replace('Bearer ', '')),
    body: JSON.parse(text),
  });
  res.writeHead(status).end();
});

beforeAll(async () => {
  process.env.PL_CORE_URL = `http://127.0.0.1:${await listen(core)}`;
});
afterAll(async () => {
  process.env.PL_CORE_URL = saved;
  await close(core);
  await prisma.$disconnect();
});

let team: { id: string };
let user: { id: string };
const start = async (role: Role) => {
  seen = [];
  status = 204;
  team = await createTeam();
  user = await createUser();
  await addMember(team.id, user.id, role);
  await addMember(team.id, (await createUser()).id, Role.OWNER);
};
const roleNow = async () =>
  (
    await prisma.teamMember.findUnique({
      where: { teamId_userId: { teamId: team.id, userId: user.id } },
    })
  )?.role;

it.each([
  [Role.ADMIN, null],
  [Role.ADMIN, Role.MEMBER],
  [Role.OWNER, null],
  [Role.OWNER, Role.ADMIN],
])('from %s to %s stops the assistants of the person', async (from, to) => {
  await start(from);
  await changeTeamMember(team.id, user.id, to);
  expect(await roleNow()).toBe(to ?? undefined);
  expect(seen).toHaveLength(1);
  expect(seen[0].url).toBe('/v1/connections/stop');
  expect(seen[0].body).toEqual({ account: team.id, user: user.id });
  expect(seen[0].claims).toMatchObject({ sub: 'system:team', acc: null });
});

it.each([
  [Role.MEMBER, null],
  [Role.MEMBER, Role.ADMIN],
  [Role.ADMIN, Role.OWNER],
])('from %s to %s needs no stop', async (from, to) => {
  await start(from);
  await changeTeamMember(team.id, user.id, to);
  expect(seen).toEqual([]);
});

it('changes nothing if the core service cannot stop them', async () => {
  await start(Role.ADMIN);
  status = 500;
  await expect(changeTeamMember(team.id, user.id, null)).rejects.toMatchObject({
    status: 502,
  });
  expect(await roleNow()).toBe(Role.ADMIN);
  await expect(deleteTeam({ id: team.id })).rejects.toMatchObject({
    status: 502,
  });
  expect(await prisma.team.count({ where: { id: team.id } })).toBe(1);
});

it('a deleted team stops all its keys', async () => {
  await start(Role.ADMIN);
  await deleteTeam({ id: team.id });
  expect(seen.map(({ body }) => body)).toEqual([{ account: team.id }]);
  expect(await prisma.team.count({ where: { id: team.id } })).toBe(0);
});
