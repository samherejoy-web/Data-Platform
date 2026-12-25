import { requireStaffLogin, staffApi } from '@/lib/staff/guard';
import { checkCode } from '@/lib/staff/second-factor';
import { staffCodeSchema, validateWithSchema } from '@/lib/zod';

export default staffApi({
  POST: async (req, res) => {
    const staff = await requireStaffLogin(req);
    const { code } = validateWithSchema(staffCodeSchema, req.body);
    await checkCode(req, res, staff, code);
    res.json({ data: {} });
  },
});
