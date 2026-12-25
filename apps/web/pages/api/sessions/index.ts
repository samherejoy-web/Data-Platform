import { api } from '@/lib/api';
import { prisma } from '@/lib/prisma';
import { endSession, requireSession } from '@/lib/session';

export default api({
  // The sessions of this person. Never send the column sessionToken.
  GET: async (req, res) => {
    const { id: current, user } = await requireSession(req, res);
    const sessions = await prisma.session.findMany({
      where: { userId: user.id, expires: { gt: new Date() } },
      select: { id: true, expires: true },
      orderBy: { expires: 'desc' },
    });
    res.json({
      data: sessions.map((session) => ({
        ...session,
        isCurrent: session.id === current,
      })),
    });
  },

  // Ends all sessions, and this one also.
  DELETE: async (req, res) => {
    const { user } = await requireSession(req, res);
    await prisma.session.deleteMany({ where: { userId: user.id } });
    await endSession(req, res);
    res.status(204).end();
  },
});
