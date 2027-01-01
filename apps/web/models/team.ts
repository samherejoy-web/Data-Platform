import { Prisma, Role, type Team } from '@prisma/client';
import { randomBytes } from 'crypto';
import type { NextApiRequest, NextApiResponse } from 'next';
import { stopConnections } from '@/lib/core/connections';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { isLower, throwIfCannotGive } from '@/lib/rbac';
import { slugify } from '@/lib/server-common';
import { requireSession } from '@/lib/session';
import { teamSlugSchema, validateWithSchema } from '@/lib/zod';
import { normalizeUser } from './user';

// Returns undefined if the slug has a team already.
const tryCreateTeam = async (userId: string, name: string, slug: string) => {
  try {
    return await prisma.team.create({
      data: { name, slug, members: { create: { userId, role: Role.OWNER } } },
    });
  } catch (error) {
    if (
      error instanceof Prisma.PrismaClientKnownRequestError &&
      error.code === 'P2002'
    ) {
      return undefined;
    }
    throw error;
  }
};

export const createTeam = async (userId: string, name: string) => {
  const slug = slugify(name);
  const team =
    slug.length >= 3 ? await tryCreateTeam(userId, name, slug) : undefined;
  if (!team) {
    throw new ApiError(409, 'Select a different team name.', undefined, {
      name: 'Select a different team name.',
    });
  }
  return team;
};

// For a new person. The slug gets an addition if the name is not free, because the answer to a
// person without a session must not show which teams exist.
export const createFirstTeam = async (userId: string, name: string) => {
  const slug = slugify(name);
  const other = `${slug || 'team'}-${randomBytes(4).toString('hex')}`;
  return (
    (slug.length >= 3 && (await tryCreateTeam(userId, name, slug))) ||
    (await tryCreateTeam(userId, name, other))
  );
};

// Only these roles can connect an assistant.
const CONNECTORS: Role[] = [Role.OWNER, Role.ADMIN];
// The core service stops the connections before the change is final. If it cannot, the change
// fails, and the person sees that. So no assistant keeps an access that nobody knows of.
const CORE_TIME = { timeout: 10_000 };

export const deleteTeam = async (key: { id: string } | { slug: string }) => {
  return await prisma.$transaction(async (tx) => {
    const team = await tx.team.delete({ where: key });
    await stopConnections(team.id);
    return team;
  }, CORE_TIME);
};

// An existing member keeps the role.
export const addTeamMember = async (
  teamId: string,
  userId: string,
  role: Role,
  db: Prisma.TransactionClient = prisma
) => {
  await db.teamMember.createMany({
    data: { teamId, userId, role },
    skipDuplicates: true,
  });
};

// Changes of members and invitations in one team wait for each other.
export const lockTeam = (tx: Prisma.TransactionClient, teamId: string) =>
  tx.$queryRaw`SELECT 1 FROM "Team" WHERE "id" = ${teamId} FOR UPDATE`;

// Changes the role of a member. The role null removes the member.
// `by` is the user who asks for the change. Without it, the member or the directory asks.
export const changeTeamMember = (
  teamId: string,
  userId: string,
  role: Role | null,
  by?: string
) =>
  prisma.$transaction(async (tx) => {
    // Without the lock, two owners can leave at the same time.
    await lockTeam(tx, teamId);
    const find = (id: string) =>
      tx.teamMember.findUnique({
        where: { teamId_userId: { teamId, userId: id } },
      });
    const member = await find(userId);
    if (!member) {
      throw new ApiError(404, 'Not found.');
    }
    if (by) {
      const actor = (await find(by))?.role ?? Role.MEMBER;
      if (member.role === Role.OWNER && actor !== Role.OWNER) {
        throw new ApiError(403, 'Only an owner can change an owner.');
      }
      if (role && role !== member.role) {
        throwIfCannotGive(actor, role);
      }
    }
    if (member.role === Role.OWNER && role !== Role.OWNER) {
      const owners = await tx.teamMember.count({
        where: { teamId, role: Role.OWNER },
      });
      if (owners <= 1) {
        throw new ApiError(409, 'A team must have an owner.', 'last_owner');
      }
    }
    if (role === null || isLower(role, member.role)) {
      await tx.invitation.deleteMany({ where: { teamId, invitedBy: userId } });
    }
    const where = { id: member.id };
    const changed =
      role === null
        ? await tx.teamMember.delete({ where })
        : await tx.teamMember.update({ where, data: { role } });
    if (
      (role === null || isLower(role, member.role)) &&
      CONNECTORS.includes(member.role)
    ) {
      await stopConnections(teamId, userId);
    }
    return changed;
  }, CORE_TIME);

export const getTeams = async (userId: string) => {
  return await prisma.team.findMany({
    where: {
      members: {
        some: {
          userId,
        },
      },
    },
    include: {
      _count: {
        select: { members: true },
      },
    },
  });
};

export const getTeamMembers = async (slug: string) => {
  const members = await prisma.teamMember.findMany({
    where: {
      team: {
        slug,
      },
    },
    include: {
      user: {
        select: {
          name: true,
          email: true,
          image: true,
        },
      },
    },
  });

  return members?.map((member) => {
    member.user = normalizeUser(member.user);
    return member;
  });
};

export const updateTeam = async (slug: string, data: Partial<Team>) => {
  return await prisma.team.update({
    where: {
      slug,
    },
    data: data,
  });
};

// Returns the member of the session, with the team of the URL.
// A person who is not in the team gets the same answer as for a team that does not exist.
export const throwIfNoTeamAccess = async (
  req: NextApiRequest,
  res: NextApiResponse
) => {
  const session = await requireSession(req, res);
  const { slug } = validateWithSchema(teamSlugSchema, req.query);
  const teamMember = await getTeamMember(session.user.id, slug);

  if (!teamMember) {
    throw new ApiError(404, 'Not found.');
  }

  return { ...teamMember, user: session.user };
};

export const getTeamMember = async (userId: string, slug: string) => {
  return await prisma.teamMember.findFirst({
    where: { userId, team: { slug } },
    include: { team: true },
  });
};
