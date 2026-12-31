import { NextRequest } from 'next/server';

const load = async (settings: Record<string, string> = {}) => {
  const values = {
    SECURITY_HEADERS_ENABLED: 'true',
    NODE_ENV: 'production',
    ...settings,
  };
  const saved = { ...process.env };
  Object.assign(process.env, values);
  jest.resetModules();
  const { default: middleware } = await import('../middleware');
  return {
    get: async (path: string) =>
      middleware(new NextRequest(`http://web.example${path}`)),
    restore: () => {
      process.env = saved;
    },
  };
};

it.each([
  '/auth/login',
  '/auth/reset-password/x',
  '/invitations/x',
  '/api/x',
  '/opt-out',
])('sends the security headers on %s', async (path) => {
  const site = await load();
  const { headers } = await site.get(path);
  site.restore();
  const policy = headers.get('content-security-policy');
  expect(policy).toContain("frame-ancestors 'none'");
  expect(policy).not.toContain('unsafe-eval');
  expect(policy).not.toContain('google');
  expect(policy).not.toContain('gstatic');
  expect(headers.get('referrer-policy')).toBe(
    'strict-origin-when-cross-origin'
  );
});

it('permits only the script files of our own server', async () => {
  const site = await load();
  const { headers } = await site.get('/auth/login');
  site.restore();
  const policy = headers.get('content-security-policy');
  expect(policy).toContain("script-src 'self';");
  expect(policy).toContain("object-src 'none'");
  expect(policy).toContain("base-uri 'none'");
});

it('permits the hosts of Razorpay only on the pay page', async () => {
  const site = await load();
  // These pages need a session.
  const session = jest
    .spyOn(global, 'fetch')
    .mockImplementation(async () => Response.json({ user: { id: 'a' } }));
  const pay = (await site.get('/teams/a/pay')).headers;
  const other = ['/teams/a/billing', '/teams/a/pay/x', '/pay'].map(
    async (path) => (await site.get(path)).headers
  );
  const others = await Promise.all(other);
  session.mockRestore();
  site.restore();
  expect(pay.get('content-security-policy')).toContain(
    'https://checkout.razorpay.com'
  );
  expect(pay.get('cross-origin-embedder-policy')).toBe('unsafe-none');
  for (const headers of others) {
    expect(headers.get('content-security-policy')).toContain('script-src');
    expect(headers.get('content-security-policy')).not.toContain('razorpay');
    expect(headers.get('cross-origin-embedder-policy')).not.toBe('unsafe-none');
  }
});

it('permits the Google hosts only with reCAPTCHA', async () => {
  const site = await load({
    RECAPTCHA_SITE_KEY: 'site',
    RECAPTCHA_SECRET_KEY: 'secret',
  });
  const { headers } = await site.get('/auth/login');
  site.restore();
  expect(headers.get('content-security-policy')).toContain('www.google.com');
});

it('does not send the policy on the SSO form, which posts to the identity provider', async () => {
  const site = await load();
  const { headers } = await site.get('/api/oauth/authorize');
  site.restore();
  expect(headers.get('content-security-policy')).toBeNull();
});

it('sends a visitor without a session to the login page', async () => {
  const site = await load();
  const asked = jest
    .spyOn(global, 'fetch')
    .mockResolvedValue(new Response('{}'));
  const reply = await site.get('/teams');
  site.restore();
  expect(reply.headers.get('location')).toContain('/auth/login');
  // The host of the request must not select the server that gets the cookie.
  expect(`${asked.mock.calls[0][0]}`).toMatch(/^http:\/\/127\.0\.0\.1:/);
  asked.mockRestore();
});

it('sends a visitor without a session to the sign-in page, with the path to come back to', async () => {
  const site = await load();
  const session = jest
    .spyOn(global, 'fetch')
    .mockImplementation(async () => Response.json({}));
  const { headers } = await site.get('/teams/a/search?view=1');
  session.mockRestore();
  site.restore();
  const target = new URL(headers.get('location') as string);
  expect(target.pathname).toBe('/auth/login');
  // Without a host, because a server behind a proxy sees only its internal address.
  expect(target.searchParams.get('callbackUrl')).toBe('/teams/a/search?view=1');
});
