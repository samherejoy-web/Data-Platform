import { requireStaffLogin, staffApi } from '@/lib/staff/guard';
import { startSetup } from '@/lib/staff/second-factor';

export default staffApi({
  POST: async (req, res) => {
    const data = await startSetup(await requireStaffLogin(req));
    res.setHeader('Cache-Control', 'no-store');
    res.json({ data });
  },
});
