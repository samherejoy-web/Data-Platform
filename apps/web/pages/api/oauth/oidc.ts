import type { OIDCAuthzResponsePayload } from '@boxyhq/saml-jackson';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { ssoApi } from '@/lib/sso/api';

export default ssoApi({
  GET: async (req, res) => {
    const { oauthController } = await jackson();
    const { redirect_url } = await oauthController.oidcAuthzResponse(
      req.query as unknown as OIDCAuthzResponsePayload
    );
    if (!redirect_url) {
      throw new ApiError(400, 'This sign-in is not valid.');
    }
    res.redirect(302, redirect_url);
  },
});
