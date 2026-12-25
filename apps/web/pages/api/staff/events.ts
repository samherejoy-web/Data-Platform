import { prisma } from '@/lib/prisma';
import { requireStaff, staffApi } from '@/lib/staff/guard';
import { staffEventsSchema, validateWithSchema } from '@/lib/zod';

const PAGE_SIZE = 50;

// The history of staff access. The filters and the answer have the same form as the audit list of
// the core service, so one page can show both.
export default staffApi({
  GET: async (req, res) => {
    await requireStaff(req, res, 'superadmin', 'compliance');
    const { actor, action, from, to, cursor } = validateWithSchema(
      staffEventsSchema,
      req.query
    );
    const events = await prisma.staffEvent.findMany({
      where: {
        // "command" is each person who used the command in the terminal.
        actor: actor === 'command' ? { startsWith: 'command:' } : actor,
        action,
        at: { gte: from, lt: to },
        id: { lt: cursor },
      },
      orderBy: { id: 'desc' },
      // One more row shows that there is a next page.
      take: PAGE_SIZE + 1,
    });
    const rows = events
      .slice(0, PAGE_SIZE)
      .map(({ actor, ...event }) => ({ ...event, actor_id: actor }));
    const more = events.length > PAGE_SIZE;
    res.json({
      data: {
        rows,
        next_cursor: more ? String(rows[rows.length - 1].id) : null,
      },
    });
  },
});
