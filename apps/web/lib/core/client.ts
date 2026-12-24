import type { NextApiRequest, NextApiResponse } from 'next';
import { prisma } from '@/lib/prisma';
import { getSession } from '@/lib/session';
import { mintCoreToken } from './token';

// The proxy must answer in less than 10 seconds.
const TIMEOUT_MS = 8000;

export class CoreError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {}
  ) {
    super(message);
  }
}

type SessionRequest = Pick<NextApiRequest, 'headers' | 'cookies'>;

// Reads the member from the database for each call, because a user can leave a team at any time.
const authorize = async (req: SessionRequest, accountId: string | null) => {
  // NextAuth writes a new cookie to the response. This call only reads, so it gets an empty one.
  const noResponse = { getHeader() {}, setHeader() {} };
  const session = await getSession(
    req as NextApiRequest,
    noResponse as unknown as NextApiResponse
  );
  const userId = session?.user?.id;
  // A session token can live longer than its user.
  if (!userId || !(await prisma.user.count({ where: { id: userId } }))) {
    throw new CoreError(401, 'unauthorized', 'Sign in to continue.');
  }
  if (accountId === null) {
    return { userId, accountId, role: null };
  }
  const member = await prisma.teamMember.findUnique({
    where: { teamId_userId: { teamId: accountId, userId } },
    select: { role: true },
  });
  if (!member) {
    throw new CoreError(403, 'forbidden', 'You are not in this team.');
  }
  return { userId, accountId, role: member.role };
};

// Calls the core service for the user of the session. The body is complete when this returns.
export const callCore = async (
  req: SessionRequest,
  path: string,
  init: RequestInit = {}
): Promise<{ response: Response; body: Buffer }> => {
  const headers = new Headers(init.headers);
  const accountId =
    headers.get('x-account-id') ??
    (req.headers['x-account-id'] as string | undefined) ??
    null;
  headers.delete('x-account-id');
  const caller = await authorize(req, accountId);
  const token = await mintCoreToken({ ...caller, staff: null, mfa: false });
  headers.set('authorization', `Bearer ${token}`);
  try {
    const response = await fetch(`${process.env.PL_CORE_URL}${path}`, {
      ...init,
      headers,
      cache: 'no-store',
      // A redirect could send the token to a different server.
      redirect: 'error',
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return { response, body: Buffer.from(await response.arrayBuffer()) };
  } catch {
    throw new CoreError(
      502,
      'core_unavailable',
      'The service is not available. Try again.'
    );
  }
};

// For server code. The account comes from the header x-account-id of `init`, or of `req`.
export const coreFetch = async <T>(
  req: SessionRequest,
  path: string,
  init?: RequestInit
): Promise<T> => {
  const { response, body } = await callCore(req, path, init);
  const data = body.length ? JSON.parse(body.toString()) : undefined;
  if (!response.ok) {
    const { code, message, fields } = data.error;
    throw new CoreError(response.status, code, message, fields);
  }
  return data as T;
};
