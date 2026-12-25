import type { NextApiRequest, NextApiResponse } from 'next';
import NextAuth from 'next-auth';
import { api } from '@/lib/api';
import { limit } from '@/lib/limits';
import { SESSION_COOKIE, authOptions } from '@/lib/nextAuth';
import { prisma } from '@/lib/prisma';
import { hashToken } from '@/lib/session-adapter';
import { emailSchema, validateWithSchema } from '@/lib/zod';

const handle = async (req: NextApiRequest, res: NextApiResponse) => {
  const [action, provider] = [req.query.nextauth ?? []].flat();
  if (action === 'signin' && provider === 'email' && req.method === 'POST') {
    // NextAuth changes an unusual text after this, so the limit would count a different email.
    const { email } = validateWithSchema(emailSchema, req.body);
    req.body.email = email;
    await limit(req, res, 'magic', email);
  }

  // With a session, NextAuth keeps the old token, or links the new account to the person of that
  // session. Without one, each sign-in is new.
  const old = action === 'callback' ? req.cookies[SESSION_COOKIE] : undefined;
  if (old) delete req.cookies[SESSION_COOKIE];

  await NextAuth(req, res, authOptions);

  if (old && String(res.getHeader('set-cookie')).includes(SESSION_COOKIE)) {
    await prisma.session.deleteMany({
      where: { sessionToken: hashToken(old) },
    });
  }
};

export default api({ GET: handle, POST: handle });
