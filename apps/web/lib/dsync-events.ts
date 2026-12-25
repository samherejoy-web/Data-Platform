import type { DirectorySyncEvent } from '@boxyhq/saml-jackson';
import { Role } from '@prisma/client';
import { addTeamMember, changeTeamMember } from 'models/team';
import { maxLengthPolicies } from './common';
import { domainOf } from './email/utils';
import { ApiError } from './errors';
import { prisma } from './prisma';

const remove = async (teamId: string, email: string) => {
  const member = await prisma.teamMember.findFirst({
    where: { teamId, user: { email } },
  });
  if (!member) return;
  try {
    await changeTeamMember(teamId, member.userId, null);
  } catch (error) {
    // The last owner stays.
    if (error instanceof ApiError) return;
    throw error;
  }
  // The user has no other team, so nobody else needs the account. A customer cannot delete staff.
  await prisma.user.deleteMany({
    where: {
      id: member.userId,
      teamMembers: { none: {} },
      staffMember: { is: null },
    },
  });
};

const add = async (teamId: string, email: string, name: string) => {
  // An existing user keeps the profile, and an existing member keeps the role.
  const user = await prisma.user.upsert({
    where: { email },
    update: {},
    create: { email, name: name.substring(0, maxLengthPolicies.name) },
  });
  await addTeamMember(teamId, user.id, Role.MEMBER);
};

// Handles the changes of users in a directory of a team. It ignores groups.
// Only the emails of the confirmed domains of this team apply.
export const handleEvents = async ({
  event,
  tenant: teamId,
  data,
}: DirectorySyncEvent) => {
  if (!('email' in data)) return;
  const email = String(data.email).toLowerCase();
  const domain = domainOf(email);
  if (
    !domain ||
    !(await prisma.teamDomain.count({ where: { domain, teamId } }))
  ) {
    return;
  }
  if (event === 'user.deleted' || data.active === false) {
    await remove(teamId, email);
  } else if (event === 'user.created' || event === 'user.updated') {
    await add(
      teamId,
      email,
      [data.first_name, data.last_name].filter(Boolean).join(' ') || email
    );
  }
};
