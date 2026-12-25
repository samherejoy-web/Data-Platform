import jackson from '@/lib/jackson';
import { ssoApi } from '@/lib/sso/api';

export default ssoApi({
  POST: async (req, res) => {
    const { oauthController } = await jackson();
    res.json(await oauthController.token(req.body));
  },
});
