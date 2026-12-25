import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { ssoApi } from '@/lib/sso/api';

export default ssoApi({
  POST: async (req, res) => {
    const { oauthController } = await jackson();
    const { RelayState, SAMLResponse } = req.body ?? {};
    const { redirect_url } = await oauthController.samlResponse({
      RelayState,
      SAMLResponse,
    });
    if (!redirect_url) {
      throw new ApiError(400, 'This sign-in is not valid.');
    }
    res.redirect(302, redirect_url);
  },
});
