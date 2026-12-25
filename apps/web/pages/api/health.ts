import { api } from '@/lib/api';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import packageInfo from '../../package.json';

export default api({
  GET: async (_req, res) => {
    try {
      await prisma.$queryRaw`SELECT 1`;
    } catch {
      throw new ApiError(503, 'The database is not available.', 'unavailable');
    }
    res.json({ version: packageInfo.version });
  },
});
