import { prisma } from '@/lib/prisma';
import { requireStaff, staffApi } from '@/lib/staff/guard';

// The audit list, the rate history and the imports have only user IDs. This gives the names, and no emails.
export default staffApi({
  GET: async (req, res) => {
    await requireStaff(
      req,
      res,
      'superadmin',
      'finance',
      'compliance',
      'operations',
      'support'
    );
    const members = await prisma.staffMember.findMany({
      select: { user: { select: { id: true, name: true } } },
      orderBy: { user: { name: 'asc' } },
    });
    res.json({ data: members.map(({ user }) => user) });
  },
});
