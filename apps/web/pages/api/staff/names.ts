import { prisma } from '@/lib/prisma';
import { requireStaff, staffApi } from '@/lib/staff/guard';

// The audit list and the rate history have only user IDs. This gives the names, and no emails.
export default staffApi({
  GET: async (req, res) => {
    await requireStaff(req, res, 'superadmin', 'finance', 'compliance');
    const members = await prisma.staffMember.findMany({
      select: { user: { select: { id: true, name: true } } },
      orderBy: { user: { name: 'asc' } },
    });
    res.json({ data: members.map(({ user }) => user) });
  },
});
