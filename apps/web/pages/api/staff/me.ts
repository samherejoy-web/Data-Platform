import { requireStaffLogin, staffApi, staffState } from '@/lib/staff/guard';

export default staffApi({
  GET: async (req, res) => {
    res.json({ data: staffState(await requireStaffLogin(req)) });
  },
});
