import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { canGive } from '@/lib/rbac';
import type { Invitation, Prisma, Role } from '@prisma/client';
import { randomUUID } from 'crypto';

export type TeamInvitation = Pick<
  Invitation,
  'id' | 'email' | 'role' | 'expires' | 'allowedDomains'
> & { url: string | null };

// An invitation by email has a secret token. Only the mail holds it, because the token shows that
// the person can read the mail. The token of a link goes only to a person who can give its role.
export const getInvitations = async (
  teamId: string,
  sentViaEmail: boolean,
  reader: Role
): Promise<TeamInvitation[]> => {
  const invitations = await prisma.invitation.findMany({
    where: {
      teamId,
      sentViaEmail,
    },
    select: {
      id: true,
      email: true,
      role: true,
      expires: true,
      token: true,
      allowedDomains: true,
    },
  });

  return invitations.map(({ token, ...invitation }) => ({
    ...invitation,
    url:
      !sentViaEmail && canGive(reader, invitation.role)
        ? `${env.appUrl}/invitations/${token}`
        : null,
  }));
};

export const getInvitation = async (
  key: { token: string } | { id: string }
) => {
  const invitation = await prisma.invitation.findUnique({
    where: key,
    include: {
      team: {
        select: {
          id: true,
          name: true,
          slug: true,
        },
      },
    },
  });

  if (!invitation) {
    throw new ApiError(404, 'Not found.');
  }

  return invitation;
};

export const createInvitation = async (
  params: Omit<
    Invitation,
    'id' | 'token' | 'expires' | 'createdAt' | 'updatedAt'
  >,
  db: Prisma.TransactionClient = prisma
) => {
  const data: Omit<Invitation, 'id' | 'createdAt' | 'updatedAt'> = {
    ...params,
    token: randomUUID(),
    expires: new Date(Date.now() + 7 * 24 * 60 * 60 * 1000),
  };

  return await db.invitation.create({
    data,
  });
};

export const deleteInvitation = async (
  key: { token: string } | { id: string }
) => {
  return await prisma.invitation.delete({
    where: key,
  });
};

export const getOpenInvitation = async (token: string) => {
  const invitation = await getInvitation({ token });

  if (invitation.expires.getTime() < Date.now()) {
    throw new ApiError(400, 'Invitation expired. Please request a new one.');
  }

  return invitation;
};
