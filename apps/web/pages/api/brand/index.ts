import { api } from '@/lib/api';
import { publicBrand } from '@/lib/brand';

// For the pages without a render on the server, for example the 404 page.
export default api({
  GET: async (_req, res) => {
    res.setHeader('cache-control', 'no-store');
    res.json({ data: await publicBrand() });
  },
});
