import { createHmac, timingSafeEqual } from 'node:crypto';

const MAX_AGE_MS = 5 * 60_000;

const sign = (text: string) =>
  createHmac('sha256', process.env.NEXTAUTH_SECRET as string)
    .update(`idp-login:${text}`)
    .digest('hex');

// The proof that an identity provider named this user. The page sends it back when the person agrees.
export const makeTicket = (userId: string) => {
  const text = `${userId}.${Date.now() + MAX_AGE_MS}`;
  return `${text}.${sign(text)}`;
};

// Returns the user, or null if the ticket is false or old.
export const readTicket = (ticket: string) => {
  const [userId, expires, signature = ''] = ticket.split('.');
  const good = Buffer.from(sign(`${userId}.${expires}`));
  const given = Buffer.from(signature);
  if (good.length !== given.length || !timingSafeEqual(good, given))
    return null;
  return Number(expires) > Date.now() ? userId : null;
};
