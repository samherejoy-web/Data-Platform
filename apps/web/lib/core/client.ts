import type { Role, StaffRole } from '@prisma/client';
import type { NextApiRequest } from 'next';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { readSession } from '@/lib/session';
import { findStaff } from '@/lib/staff/guard';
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
  staff: StaffRole | null;
  mfa: boolean;
};

// `fetch` reads the path in the same way, so ".." cannot change the result after this check.
const isAdminPath = (path: string) =>
  /^\/v1\/admin(\/|$)/.test(new URL(path, 'http://core').pathname);

// Staff rights go only to the admin paths. On all other paths, staff are normal members.
const staffRights = async (sessionId: string, path: string) => {
  const staff = isAdminPath(path) ? await findStaff(prisma, sessionId) : null;
  return {
    staff: staff?.role ?? null,
    mfa: staff?.secondFactor === 'active',
  };
};

// Reads the member from the database for each call, because a user can leave a team at any time.
export const authorizeCore = async (
  req: SessionRequest,
  accountId: string | null,
  path: string
): Promise<Caller> => {
  const session = await readSession(req);
  if (!session) {
    throw new CoreError(401, 'unauthorized', 'Sign in to continue.');
  }
  const userId = session.user.id;
  if (accountId === null) {
    const rights = await staffRights(session.id, path);
    return { userId, accountId, role: null, ...rights };
  }
  const member = await prisma.teamMember.findUnique({
    where: { teamId_userId: { teamId: accountId, userId } },
    select: { role: true },
  });
  if (!member) {
    throw new CoreError(403, 'forbidden', 'You are not in this team.');
  }
  const rights = await staffRights(session.id, path);
  return { userId, accountId, role: member.role, ...rights };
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

// The body is complete when this returns.
const send = async (
  path: string,
  headers: Headers,
  init: RequestInit
): Promise<{ response: Response; body: Buffer }> => {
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

// Calls the core service for this caller.
export const callCore = async (
  caller: Caller,
  path: string,
  init: RequestInit = {}
) => {
  const headers = new Headers(init.headers);
  headers.delete('x-account-id');
  const token = await mintCoreToken(caller);
  headers.set('authorization', `Bearer ${token}`);
  return send(path, headers, init);
};

// Sends a signed event of a payment provider. It has no token, because it is for no user.
export const callWebhook = (path: string, headers: Headers, body?: Buffer) =>
  send(path, headers, { method: 'POST', body: body as BodyInit | undefined });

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
  const caller = await authorizeCore(req, accountId, path);
  const { response, body } = await callCore(caller, path, init);
  const data = body.length ? JSON.parse(body.toString()) : undefined;
  if (!response.ok) {
    const { code, message, fields } = data.error;
    throw new CoreError(response.status, code, message, fields);
  }
  return data as T;
};
