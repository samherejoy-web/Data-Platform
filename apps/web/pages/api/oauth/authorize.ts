import type { NextApiRequest, NextApiResponse } from 'next';
import { ssoApi } from '@/lib/sso/api';
import jackson from '@/lib/jackson';

const authorize = async (req: NextApiRequest, res: NextApiResponse) => {
  const { oauthController } = await jackson();
  // One value for each name. A list could pass a check for one value and use a different one.
  const params: any = Object.fromEntries(
    Object.entries(req.method === 'GET' ? req.query : (req.body ?? {})).filter(
      ([, value]) => typeof value === 'string'
    )
  );
  const { redirect_url, authorize_form } =
    await oauthController.authorize(params);

  if (redirect_url) {
    res.redirect(302, redirect_url);
  } else {
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    res.send(authorize_form);
  }
};

export default ssoApi({ GET: authorize, POST: authorize });
