import { api } from '@/lib/api';
import { requireSession } from '@/lib/session';
import { createTeamSchema, validateWithSchema } from '@/lib/zod';
import { createTeam, getTeams } from 'models/team';

export default api({
  GET: async (req, res) => {
    const { user } = await requireSession(req, res);
    res.json({ data: await getTeams(user.id) });
  },

  POST: async (req, res) => {
    const { user } = await requireSession(req, res);
    const { name } = validateWithSchema(createTeamSchema, req.body);
    res.json({ data: await createTeam(user.id, name) });
  },
});
