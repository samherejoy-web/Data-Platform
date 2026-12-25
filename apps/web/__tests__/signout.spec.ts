import { prisma } from '@/lib/prisma';
import { createUser, sessionCookie } from './core/support';
import { call } from './support';

afterAll(() => prisma.$disconnect());

it('removes the session cookie that an https site uses', async () => {
  process.env.APP_URL = 'https://web.example';
  process.env.NEXTAUTH_URL = 'https://web.example';
  // The cookie name depends on the URL when the module loads.
  jest.resetModules();
  const signOut = await import('pages/api/auth/custom-signout');
  const user = await createUser();
  const reply = await call(signOut, {
    method: 'POST',
    cookie: `__Secure-${await sessionCookie(user.id)}`,
  });
  expect(reply.status).toBe(200);
  expect(reply.headers['set-cookie']?.[0]).toMatch(
    /^__Secure-next-auth\.session-token=; .*Expires=Thu, 01 Jan 1970.*Secure/
  );
  expect(await prisma.session.count({ where: { userId: user.id } })).toBe(0);
});
