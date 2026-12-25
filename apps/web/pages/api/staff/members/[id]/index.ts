import { requireStaff, staffApi } from '@/lib/staff/guard';
import { changeMember } from '@/lib/staff/members';
import { staffChangeSchema, validateWithSchema } from '@/lib/zod';

export default staffApi({
  PATCH: async (req, res) => {
    const staff = await requireStaff(req, res, 'superadmin');
    const { reason, role, disabled } = validateWithSchema(
      staffChangeSchema,
      req.body
    );
    // The schema permits only one of the two.
    const change = role ? { role } : { disabled: Boolean(disabled) };
    const data = await changeMember(
      staff,
      req.query.id as string,
      change,
      reason
    );
    res.json({ data });
  },
});
