import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import { getTeamMember } from 'models/team';
import { throwIfNotAllowed } from 'models/user';
import join from 'pages/api/auth/join';
import { availableRoles } from '@/lib/permissions';
import { prisma } from '@/lib/prisma';
import { validateInvitationRole } from '@/lib/rbac';
import { addMember, createTeam, createUser } from './core/support';

afterAll(() => prisma.$disconnect());

describe('the billing role', () => {
  it('gives access to the team', async () => {
    const user = await createUser();
    const team = await createTeam();
    await addMember(team.id, user.id, Role.BILLING);
    expect((await getTeamMember(user.id, team.slug)).role).toBe('BILLING');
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
  expect(() => validateInvitationRole(Role.ADMIN, Role.OWNER)).toThrow();
  expect(() => validateInvitationRole(Role.ADMIN, Role.ADMIN)).not.toThrow();
  expect(() => validateInvitationRole(Role.OWNER, Role.OWNER)).not.toThrow();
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
    const res = { status: () => res, json: () => res } as any;
    const body = {
      name: 'New',
      email,
      password: 'long-password',
      inviteToken: token,
    };
    await join({ method: 'POST', body } as any, res);
    const user = await prisma.user.findUniqueOrThrow({ where: { email } });
    expect(user.emailVerified !== null).toBe(sentViaEmail);
  }
);
