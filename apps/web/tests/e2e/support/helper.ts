import { prisma } from '@/lib/prisma';

export const user = {
  name: 'Jackson',
  email: 'jackson@company.example',
  password: 'password',
} as const;

export const team = {
  name: 'Example',
  slug: 'example',
} as const;

// flow.spec.ts tests the confirmation by email. The other tests use this short way.
export const confirmEmail = (email: string) =>
  prisma.user.update({ where: { email }, data: { emailVerified: new Date() } });
