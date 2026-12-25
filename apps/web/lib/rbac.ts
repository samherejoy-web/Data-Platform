import { Role } from '@prisma/client';
import { ApiError } from './errors';

const RANK = { OWNER: 3, ADMIN: 2, BILLING: 1, MEMBER: 1 };

export const isLower = (role: Role, than: Role) => RANK[role] < RANK[than];

// Only an owner gives the roles OWNER and BILLING.
export const canGive = (giver: Role, role: Role) =>
  giver === Role.OWNER ||
  (giver === Role.ADMIN && (role === Role.ADMIN || role === Role.MEMBER));

// Only an owner changes or removes an owner. See changeTeamMember.
export const canChange = (actor: Role, role: Role) =>
  role !== Role.OWNER || actor === Role.OWNER;

export const throwIfCannotGive = (giver: Role, role: Role) => {
  if (!canGive(giver, role)) {
    throw new ApiError(403, 'Your role does not permit this role.');
  }
};
