import { api } from '@/lib/api';
import { latestBrand } from '@/lib/brand';

// The browser asks one time after the first page. So a page that has an old brand, or none (for
// example the 404 page), gets the new one.
export default api({
  GET: async (_req, res) => {
    res.setHeader('cache-control', 'no-store');
    res.json({ data: await latestBrand() });
  },
});
