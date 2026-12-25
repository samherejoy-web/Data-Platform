import { requireStaff, staffApi } from '@/lib/staff/guard';
import { listMembers } from '@/lib/staff/members';

export default staffApi({
  GET: async (req, res) => {
    await requireStaff(req, res, 'superadmin');
    res.json({ data: await listMembers() });
  },
});
