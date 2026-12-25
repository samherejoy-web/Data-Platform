import { api } from '@/lib/api';
import env from '@/lib/env';
import jackson from '@/lib/jackson';
import { requireSession } from '@/lib/session';

// The list of directory sync providers.
export default api(
  {
    GET: async (req, res) => {
      await requireSession(req, res);
      const { directorySync } = await jackson();
      res.json({ data: directorySync.providers() });
    },
  },
  { enabled: () => env.teamFeatures.dsync }
);
