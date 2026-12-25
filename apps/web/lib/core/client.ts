import type { Role } from '@prisma/client';
import type { NextApiRequest, NextApiResponse } from 'next';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { getSession } from '@/lib/session';
import { mintCoreToken } from './token';

// The proxy must answer in less than 10 seconds.
const TIMEOUT_MS = 8000;
const MAX_ANSWER_BYTES = 5 * 1024 * 1024;

export class CoreError extends ApiError {
  constructor(
    status: number,
    code: string,
    message: string,
    fields: Record<string, string> = {}
  ) {
    super(status, message, code, fields);
  }
}

type SessionRequest = Pick<NextApiRequest, 'headers' | 'cookies'>;

export type Caller = {
  userId: string;
  accountId: string | null;
  role: Role | null;
};

// Reads the member from the database for each call, because a user can leave a team at any time.
export const authorizeCore = async (
  req: SessionRequest,
  accountId: string | null
): Promise<Caller> => {
  // NextAuth writes a new cookie to the response. This call only reads, so it gets an empty one.
  const noResponse = { getHeader() {}, setHeader() {} };
  const session = await getSession(
    req as NextApiRequest,
    noResponse as unknown as NextApiResponse
  );
  const userId = session?.user?.id;
  if (!userId) {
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

const readAnswer = async (response: Response) => {
  const chunks: Uint8Array[] = [];
  let size = 0;
  const stream = response.body as unknown as AsyncIterable<Uint8Array> | null;
  for await (const chunk of stream ?? []) {
    size += chunk.length;
    // Leaving the loop also closes the connection.
    if (size > MAX_ANSWER_BYTES) {
      throw new CoreError(
        502,
        'answer_too_large',
        'The answer of the service is too large.'
      );
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
};

// Calls the core service for this caller. The body is complete when this returns.
export const callCore = async (
  caller: Caller,
  path: string,
  init: RequestInit = {}
): Promise<{ response: Response; body: Buffer }> => {
  const headers = new Headers(init.headers);
  headers.delete('x-account-id');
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
    return { response, body: await readAnswer(response) };
  } catch (error) {
    if (error instanceof CoreError) throw error;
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
  const accountId =
    new Headers(init?.headers).get('x-account-id') ??
    (req.headers['x-account-id'] as string | undefined) ??
    null;
  const caller = await authorizeCore(req, accountId);
  const { response, body } = await callCore(caller, path, init);
  const data = body.length ? JSON.parse(body.toString()) : undefined;
  if (!response.ok) {
    const { code, message, fields } = data.error;
    throw new CoreError(response.status, code, message, fields);
  }
  return data as T;
};
