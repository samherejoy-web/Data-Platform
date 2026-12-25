import { Prisma } from '@prisma/client';
import { api } from '@/lib/api';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { updateTeamSchema, validateWithSchema } from '@/lib/zod';
import { deleteTeam, throwIfNoTeamAccess, updateTeam } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

const taken = (field: string, message: string) =>
  new ApiError(409, message, undefined, { [field]: message });

export default api({
  GET: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team', 'read');
    res.json({ data: member.team });
  },

  PUT: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team', 'update');
    const { name, slug, domain } = validateWithSchema(
      updateTeamSchema,
      req.body
    );
    try {
      const data = await updateTeam(member.team.slug, { name, slug, domain });
      res.json({ data });
    } catch (error) {
      if (
        error instanceof Prisma.PrismaClientKnownRequestError &&
        error.code === 'P2002'
      ) {
        const target = (error.meta?.target ?? []) as string[];
        if (target.includes('slug')) {
          throw taken('slug', 'This slug is already taken for a team.');
        }
        if (target.includes('domain')) {
          throw taken(
            'domain',
            'This domain is already associated with a team.'
          );
        }
      }
      throw error;
    }
  },

  DELETE: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    if (!env.teamFeatures.deleteTeam) {
      throw new ApiError(404, 'Not found.');
    }
    throwIfNotAllowed(member, 'team', 'delete');
    await deleteTeam({ id: member.teamId });
    res.status(204).end();
  },
});
