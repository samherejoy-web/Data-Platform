import { requireStaff, staffApi } from '@/lib/staff/guard';
import { type MemberChange, changeMember } from '@/lib/staff/members';
import { staffChangeSchema, validateWithSchema } from '@/lib/zod';

export default staffApi({
  PATCH: async (req, res) => {
    const staff = await requireStaff(req, res, 'superadmin');
    const { reason, ...change } = validateWithSchema(
      staffChangeSchema,
      req.body
    );
    const data = await changeMember(
      staff,
      req.query.id as string,
      change as MemberChange,
      reason
    );
    res.json({ data });
  },
});
