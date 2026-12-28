import { prisma } from '@/lib/prisma';
import { requireStaff, staffApi } from '@/lib/staff/guard';

const ROWS = 50;

// The names of the teams. The core service has their status, plan and credits.
export default staffApi({
  GET: async (req, res) => {
    await requireStaff(req, res, 'superadmin', 'finance', 'support');
    const { search, id } = req.query;
    const text = typeof search === 'string' ? search.trim().slice(0, 100) : '';
    const ids = typeof id === 'string' ? id.split(',').slice(0, 100) : null;
    const teams = await prisma.team.findMany({
      where: ids
        ? { id: { in: ids } }
        : text
          ? {
              OR: [
                { name: { contains: text, mode: 'insensitive' } },
                { slug: { contains: text, mode: 'insensitive' } },
                { id: text },
              ],
            }
          : undefined,
      select: { id: true, name: true, slug: true, createdAt: true },
      orderBy: { createdAt: 'desc' },
      take: ids ? 100 : ROWS,
    });
    res.json({ data: teams });
  },
});
