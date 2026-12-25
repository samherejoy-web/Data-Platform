import { requireStaffLogin, staffApi } from '@/lib/staff/guard';
import { confirmSetup } from '@/lib/staff/second-factor';
import { staffCodeSchema, validateWithSchema } from '@/lib/zod';

export default staffApi({
  POST: async (req, res) => {
    const staff = await requireStaffLogin(req);
    const { code } = validateWithSchema(staffCodeSchema, req.body);
    const recoveryCodes = await confirmSetup(req, res, staff, code);
    res.setHeader('Cache-Control', 'no-store');
    res.json({ data: { recoveryCodes } });
  },
});
