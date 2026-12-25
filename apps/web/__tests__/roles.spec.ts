import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import { getTeamMember } from 'models/team';
import { throwIfNotAllowed } from 'models/user';
import * as join from 'pages/api/auth/join';
import { availableRoles } from '@/lib/permissions';
import { prisma } from '@/lib/prisma';
import { canChange, canGive } from '@/lib/rbac';
import { addMember, createTeam, createUser } from './core/support';
import { call } from './support';

afterAll(() => prisma.$disconnect());

describe('the billing role', () => {
  it('gives access to the team', async () => {
    const user = await createUser();
    const team = await createTeam();
    await addMember(team.id, user.id, Role.BILLING);
    expect((await getTeamMember(user.id, team.slug))?.role).toBe('BILLING');
  });

  it('can manage payments, but not members', () => {
    const member = { role: Role.BILLING };
    expect(throwIfNotAllowed(member, 'team', 'read')).toBe(true);
    expect(throwIfNotAllowed(member, 'team_payments', 'update')).toBe(true);
    for (const resource of ['team_member', 'team_api_key', 'team_sso'] as const)
      expect(() => throwIfNotAllowed(member, resource, 'read')).toThrow();
    expect(() => throwIfNotAllowed(member, 'team', 'delete')).toThrow();
  });

  it('is in the list of roles', () => {
    expect(availableRoles.map((role) => role.id)).toContain('BILLING');
  });
});

it('lets only an owner invite an owner', () => {
  expect(canGive(Role.ADMIN, Role.OWNER)).toBe(false);
  expect(canGive(Role.ADMIN, Role.ADMIN)).toBe(true);
  expect(canGive(Role.OWNER, Role.OWNER)).toBe(true);
});

it.each([
  ['a link', false],
  ['an email', true],
])(
  'confirms the email of a new user only if the invitation came by email: %s',
  async (_name, sentViaEmail) => {
    const team = await createTeam();
    const email = `${randomUUID()}@company.example`;
    const token = randomUUID();
    await prisma.invitation.create({
      data: {
        teamId: team.id,
        invitedBy: (await createUser()).id,
        email: sentViaEmail ? email : null,
        sentViaEmail,
        token,
        expires: new Date(Date.now() + 60_000),
      },
    });
    const body = {
      name: 'New',
      email,
      password: 'long-password',
      inviteToken: token,
    };
    expect((await call(join, { method: 'POST', body })).status).toBe(201);
    const user = await prisma.user.findUniqueOrThrow({ where: { email } });
    expect(user.emailVerified !== null).toBe(sentViaEmail);
  }
);

it('only an owner can change an owner, as in changeTeamMember', () => {
  for (const { id } of availableRoles) {
    expect(canChange(Role.OWNER, id)).toBe(true);
    expect(canChange(Role.ADMIN, id)).toBe(id !== Role.OWNER);
  }
});
