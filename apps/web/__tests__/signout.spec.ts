import { prisma } from '@/lib/prisma';
import { createUser, sessionCookie } from './core/support';

afterAll(() => prisma.$disconnect());

it('removes the session cookie that an https site uses', async () => {
  process.env.APP_URL = 'https://web.example';
  process.env.NEXTAUTH_URL = 'https://web.example';
  // The cookie name depends on the URL when the module loads.
  jest.resetModules();
  const { default: signOut } = await import('pages/api/auth/custom-signout');
  const cookie = `__Secure-${await sessionCookie((await createUser()).id)}`;
  const cookies = { [cookie.split('=')[0]]: cookie.split('=')[1] };
  const headers: Record<string, unknown> = {};
  const res = {
    getHeader: (name: string) => headers[name],
    setHeader: (name: string, value: unknown) => (headers[name] = value),
    status: jest.fn(() => res),
    json: () => res,
  } as any;
  await signOut({ method: 'POST', headers: { cookie }, cookies } as any, res);
  expect(res.status).toHaveBeenCalledWith(200);
  expect(headers['Set-Cookie']).toMatch(
    /^__Secure-next-auth\.session-token=; .*Expires=Thu, 01 Jan 1970/
  );
});
