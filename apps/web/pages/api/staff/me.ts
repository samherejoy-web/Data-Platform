import { requireStaffLogin, staffApi, staffState } from '@/lib/staff/guard';

export default staffApi({
  GET: async (req, res) => {
    const staff = await requireStaffLogin(req);
    res.json({ data: { id: staff.userId, ...staffState(staff) } });
  },
});
