import { api } from '@/lib/api';

// Each address below /api that does not exist. A staff route gives the same answer to a stranger,
// so nobody can find the staff routes. This also reads the body in the same way as those routes.
export default api({}, { enabled: () => false });
