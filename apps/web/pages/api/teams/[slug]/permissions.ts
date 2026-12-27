import { api } from '@/lib/api';
import { permissions } from '@/lib/permissions';
import { throwIfNoTeamAccess } from 'models/team';

// Get permissions for a team for the current user
export default api({
  GET: async (req, res) => {
    const { role } = await throwIfNoTeamAccess(req, res);
    res.json({ data: permissions[role], role });
  },
});
