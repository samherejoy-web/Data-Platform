import jackson from '@/lib/jackson';
import { ssoApi } from '@/lib/sso/api';

export default ssoApi({
  GET: async (_req, res) => {
    const { spConfig } = await jackson();
    const { publicKey } = await spConfig.get();
    res.setHeader('Content-Type', 'application/x-x509-ca-cert').send(publicKey);
  },
});
