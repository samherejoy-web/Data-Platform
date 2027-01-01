import type { DirectorySyncEvent } from '@boxyhq/saml-jackson';
import { Role, type TeamMember } from '@prisma/client';
import { addTeamMember, changeTeamMember } from 'models/team';
import { maxLengthPolicies } from './common';
import { domainOf } from './email/utils';
import { ApiError } from './errors';
import { prisma } from './prisma';

const remove = async ({ teamId, userId }: TeamMember) => {
  try {
    await changeTeamMember(teamId, userId, null);
  } catch (error) {
    // The last owner stays, and a person without a membership needs no change. Each other error goes
    // to the directory, which must then send the change again.
    if (error instanceof ApiError && [404, 409].includes(error.status)) return;
    throw error;
  }
  // The user has no other team, so nobody else needs the account. A customer cannot delete staff.
  await prisma.user.deleteMany({
    where: {
      id: userId,
      teamMembers: { none: {} },
      staffMember: { is: null },
    },
  });
};

const add = async (
  teamId: string,
  email: string,
  name: string,
  directoryUserId: string
) => {
  // An existing user keeps the profile, and an existing member keeps the role.
  const user = await prisma.user.upsert({
    where: { email },
    update: {},
    create: { email, name: name.substring(0, maxLengthPolicies.name) },
  });
  await addTeamMember(teamId, user.id, Role.MEMBER);
  await prisma.teamMember.updateMany({
    where: { teamId, userId: user.id, directoryUserId: null },
    data: { directoryUserId },
  });
};

// Handles the changes of users in a directory of a team. It ignores groups.
// Only the emails of the confirmed domains of this team apply to a person that we do not know yet.
export const handleEvents = async ({
  event,
  tenant: teamId,
  directory_id,
  data,
}: DirectorySyncEvent) => {
  if (!('email' in data)) return;
  const directoryUserId = `${directory_id}:${data.id}`;
  const isGone = event === 'user.deleted' || data.active === false;
  // The email of the person can change in the directory or in our app, but this ID cannot.
  const known = await prisma.teamMember.findUnique({
    where: { teamId_directoryUserId: { teamId, directoryUserId } },
  });
  if (known) {
    if (isGone) await remove(known);
    return;
  }

  const email = String(data.email).toLowerCase();
  const domain = domainOf(email);
  if (
    !domain ||
    !(await prisma.teamDomain.count({ where: { domain, teamId } }))
  ) {
    return;
  }
  if (isGone) {
    const member = await prisma.teamMember.findFirst({
      where: { teamId, directoryUserId: null, user: { email } },
    });
    if (member) await remove(member);
  } else if (event === 'user.created' || event === 'user.updated') {
    await add(
      teamId,
      email,
      [data.first_name, data.last_name].filter(Boolean).join(' ') || email,
      directoryUserId
    );
  }
};
