import { hashPassword } from '@/lib/auth';
import { prisma } from '@/lib/prisma';
import { createUser } from './core/support';
import { call, route } from './support';

// Nothing listens on this port.
process.env.PL_REDIS_URL = 'redis://127.0.0.1:1/0';

afterAll(() => prisma.$disconnect());

it('login works without Valkey, and the log shows the fault', async () => {
  const log = jest.spyOn(console, 'error').mockImplementation();
  const { email } = await prisma.user.update({
    where: { id: (await createUser()).id },
    data: {
      password: await hashPassword('the-password'),
      emailVerified: new Date(),
    },
  });
  const start = Date.now();
  const reply = await call(route('auth/login'), {
    method: 'POST',
    body: { email, password: 'the-password' },
  });
  expect(reply.status).toBe(200);
  expect(Date.now() - start).toBeLessThan(4000);
  const lines = JSON.stringify(log.mock.calls);
  expect(lines).toContain('rate limit');
  expect(lines).not.toContain(email);

  // The server counts in its own memory.
  const statuses: number[] = [];
  for (let i = 0; i < 6; i++)
    statuses.push(
      (
        await call(route('auth/login'), {
          method: 'POST',
          body: { email, password: 'wrong-password' },
        })
      ).status
    );
  expect(statuses).toEqual([401, 401, 401, 401, 401, 429]);
  log.mockRestore();
});
