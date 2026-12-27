import { api } from '@/lib/api';
import { confirmOptOut } from '@/lib/core/opt-out';
import { limit } from '@/lib/limits';
import { confirmEmailSchema, validateWithSchema } from '@/lib/zod';

// Only the button on the page calls this. A mail scanner opens links, but it does not click.
export default api({
  POST: async (req, res) => {
    const { token } = validateWithSchema(confirmEmailSchema, req.body);
    await limit(req, res, 'confirm');
    await confirmOptOut(token);
    res.json({ data: {} });
  },
});
