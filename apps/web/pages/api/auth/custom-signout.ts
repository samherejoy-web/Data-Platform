import { api } from '@/lib/api';
import { endSession } from '@/lib/session';

export default api({
  POST: async (req, res) => {
    await endSession(req, res);
    res.json({ data: {} });
  },
});
