import { api } from '@/lib/api';

// An unknown address below /api/staff gives the same answer as a staff route gives to a stranger.
export default api({}, { enabled: () => false });
