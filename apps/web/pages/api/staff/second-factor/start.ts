import { requireStaffLogin, staffApi } from '@/lib/staff/guard';
import { startSetup } from '@/lib/staff/second-factor';
import { staffSetupSchema, validateWithSchema } from '@/lib/zod';

export default staffApi({
  POST: async (req, res) => {
    const staff = await requireStaffLogin(req);
    const { password } = validateWithSchema(staffSetupSchema, req.body);
    const data = await startSetup(req, res, staff, password);
    res.setHeader('Cache-Control', 'no-store');
    res.json({ data });
  },
});
