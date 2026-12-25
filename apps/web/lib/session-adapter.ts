import { createHash } from 'node:crypto';
import { PrismaAdapter } from '@next-auth/prisma-adapter';
import type { Adapter, AdapterSession } from 'next-auth/adapters';
import { prisma } from './prisma';

// The database has only this hash. So a copy of the table cannot open a session.
export const hashToken = (token: string) =>
  createHash('sha256').update(token).digest('hex');

const base = PrismaAdapter(prisma) as Required<Adapter>;

// NextAuth puts the token of its results in the cookie, so each result gets the real token back.
export const adapter: Adapter = {
  ...base,
  // Each email in the table has small letters.
  getUserByEmail: (email) => base.getUserByEmail(email.toLowerCase()),
  createUser: (user) =>
    base.createUser({ ...user, email: user.email.toLowerCase() }),
  createSession: async (session) => ({
    ...(await base.createSession({
      ...session,
      sessionToken: hashToken(session.sessionToken),
    })),
    sessionToken: session.sessionToken,
  }),
  getSessionAndUser: async (sessionToken) => {
    const found = await base.getSessionAndUser(hashToken(sessionToken));
    if (!found) return null;
    const { id } = found.session as AdapterSession & { id: string };
    return {
      session: { ...found.session, sessionToken },
      // NextAuth gives only the user to the session callback in lib/nextAuth.ts.
      user: { ...found.user, sessionId: id },
    };
  },
  updateSession: async (session) => {
    const saved = await base.updateSession({
      ...session,
      sessionToken: hashToken(session.sessionToken),
    });
    return saved && { ...saved, sessionToken: session.sessionToken };
  },
  deleteSession: async (sessionToken) => {
    await prisma.session.deleteMany({
      where: { sessionToken: hashToken(sessionToken) },
    });
  },
};
