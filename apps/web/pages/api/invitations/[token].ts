import { api } from '@/lib/api';
import { limit } from '@/lib/limits';
import { getInvitationSchema, validateWithSchema } from '@/lib/zod';
import { getOpenInvitation } from 'models/invitation';

// Get the invitation by token
export default api({
  GET: async (req, res) => {
    const { token } = validateWithSchema(getInvitationSchema, req.query);
    await limit(req, res, 'invitation');
    res.json({ data: await getOpenInvitation(token) });
  },
});
