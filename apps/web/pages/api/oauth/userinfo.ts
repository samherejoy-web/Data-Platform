import { ApiError } from '@/lib/errors';
import { extractAuthToken } from '@/lib/server-common';
import { ssoApi } from '@/lib/sso/api';
import { readProfile } from '@/lib/sso/profile';

export default ssoApi({
  GET: async (req, res) => {
    const token = extractAuthToken(req);
    if (!token) {
      throw new ApiError(401, 'The access token is missing.');
    }
    res.json(await readProfile(token));
  },
});
