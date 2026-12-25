import { requireStaff, staffApi } from '@/lib/staff/guard';
import { resetSecondFactor } from '@/lib/staff/members';
import { spendCode } from '@/lib/staff/second-factor';
import {
  staffCodeSchema,
  staffReasonSchema,
  validateWithSchema,
} from '@/lib/zod';

export default staffApi({
  POST: async (req, res) => {
    const staff = await requireStaff(req, res, 'superadmin');
    const { reason } = validateWithSchema(staffReasonSchema, req.body);
    const id = req.query.id as string;
    if (id === staff.userId) {
      // A stolen session must not be able to change its own second factor.
      const { code } = validateWithSchema(staffCodeSchema, req.body);
      await spendCode(res, id, code);
    }
    await resetSecondFactor(staff, id, reason);
    res.json({ data: {} });
  },
});
