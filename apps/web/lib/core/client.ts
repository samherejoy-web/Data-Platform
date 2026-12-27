import type { Role, StaffRole } from '@prisma/client';
import type { NextApiRequest } from 'next';
import { ApiError } from '@/lib/errors';
import { prisma } from '@/lib/prisma';
import { readSession } from '@/lib/session';
import { findStaff } from '@/lib/staff/guard';
import { mintCoreToken } from './token';

// The proxy must answer in less than 10 seconds.
const TIMEOUT_MS = 8000;
// A large file goes on in parts, and a slow line needs more time.
const FILE_TIMEOUT_MS = 5 * 60 * 1000;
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
  // True for staff who look at the pages of a team that is not theirs.
  view?: boolean;
};

// The core service has the same list. It also needs an open view of this person and this team.
const VIEW_ROLES: StaffRole[] = ['superadmin', 'support'];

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
    const staff = await findStaff(prisma, session.id);
    if (
      staff?.secondFactor !== 'active' ||
      !VIEW_ROLES.includes(staff.role) ||
      isAdminPath(path)
    )
      throw new CoreError(403, 'forbidden', 'You are not in this team.');
    // The token has the role of the owner, so all pages show. It has no staff rights.
    return {
      userId,
      accountId,
      role: 'OWNER',
      staff: null,
      mfa: true,
      view: true,
    };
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

const request = async <T>(
  path: string,
  headers: Headers,
  init: RequestInit,
  timeout: number,
  read: (response: Response) => Promise<T>
): Promise<T> => {
  try {
    const response = await fetch(`${process.env.PL_CORE_URL}${path}`, {
      ...init,
      headers,
      cache: 'no-store',
      // A redirect could send the token to a different server.
      redirect: 'error',
      signal: AbortSignal.timeout(timeout),
    });
    return await read(response);
  } catch (error) {
    if (error instanceof CoreError) throw error;
    throw new CoreError(
      502,
      'core_unavailable',
      'The service is not available. Try again.'
    );
  }
};

// The body is complete when this returns.
const send = (path: string, headers: Headers, init: RequestInit) =>
  request(path, headers, init, TIMEOUT_MS, async (response) => ({
    response,
    body: await readAnswer(response),
  }));

const callerHeaders = async (caller: Caller, first?: HeadersInit) => {
  const headers = new Headers(first);
  headers.delete('x-account-id');
  headers.set('authorization', `Bearer ${await mintCoreToken(caller)}`);
  return headers;
};

// Calls the core service for this caller.
export const callCore = async (
  caller: Caller,
  path: string,
  init: RequestInit = {}
) => {
  return send(path, await callerHeaders(caller, init.headers), init);
};

// Gives a file. The body is a stream, so its size has no limit here.
export const callFile = async (caller: Caller, path: string) =>
  request(
    path,
    await callerHeaders(caller),
    { method: 'GET' },
    FILE_TIMEOUT_MS,
    async (response) => response
  );

// The core service does not know the users and the accounts, so it cannot refuse a wrong ID.
const ACCOUNT_PATH = /^\/v1\/admin\/accounts\/([^/]+)/;
const LIMIT_PATH = /^\/v1\/credits\/limits\/([^/]+)/;

const decoded = (pathname: string) => {
  try {
    return decodeURIComponent(pathname);
  } catch {
    throw new CoreError(400, 'bad_path', 'This address is not valid.');
  }
};

export const checkTarget = async (
  { accountId, staff }: Caller,
  path: string
) => {
  // The core service decodes the path, so "%61ccounts" is also "accounts" there.
  const pathname = decoded(new URL(path, 'http://core').pathname);
  const account = ACCOUNT_PATH.exec(pathname)?.[1];
  const user = LIMIT_PATH.exec(pathname)?.[1];
  let known = true;
  // For all other persons, the core service refuses the request.
  if (account && staff)
    known = !!(await prisma.team.findUnique({
      where: { id: account },
      select: { id: true },
    }));
  if (user && accountId)
    known = !!(await prisma.teamMember.findUnique({
      where: {
        teamId_userId: { teamId: accountId, userId: user },
      },
      select: { id: true },
    }));
  if (!known)
    throw new CoreError(
      404,
      'not_found',
      account ? 'This team does not exist.' : 'This person is not in the team.'
    );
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
