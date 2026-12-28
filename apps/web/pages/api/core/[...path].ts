import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { NextApiRequest, NextApiResponse } from 'next';
import { sendApiError } from '@/lib/api';
import {
  CoreError,
  authorizeCore,
  callCore,
  callFile,
  callWebhook,
  checkTarget,
} from '@/lib/core/client';
import { hasGoodOrigin } from '@/lib/core/origin';
import { RAW_URL, corePath, sendBadPath } from '@/lib/core/path';
import { limitAccount, limitAddress } from '@/lib/limits';

// The proxy sends the body without changes, so Next.js must not read it.
export const config = { api: { bodyParser: false } };

const METHODS = ['GET', 'HEAD', 'POST', 'PATCH', 'PUT', 'DELETE'];
const MAX_BODY_BYTES = 2 * 1024 * 1024;
// Only these headers pass. So cookies, tokens and forwarding headers never do.
const REQUEST_HEADERS = ['accept', 'content-type'];
const RESPONSE_HEADERS = [
  'cache-control',
  'content-disposition',
  'content-security-policy',
  'content-type',
  'etag',
  'retry-after',
  'x-content-type-options',
  'x-request-id',
];

// The payment providers call these paths. They have no session and no origin of our site. The core
// service checks their signature, which is for the raw body. No other header goes on.
const WEBHOOK_HEADERS: Record<string, string[]> = {
  '/v1/webhooks/stripe': ['content-type', 'stripe-signature'],
  '/v1/webhooks/razorpay': [
    'content-type',
    'x-razorpay-signature',
    'x-razorpay-event-id',
  ],
};
// The file of a list audit. The core service has the same limit.
const MAX_LIST_BYTES = 5 * 1024 * 1024;
// The core service has the same limit.
const MAX_WEBHOOK_BYTES = 1024 * 1024;

// An export can be larger than the limit of a normal answer.
const FILE_PATH = /^\/v1\/exports\/[0-9a-f-]{36}\/file$/;

const pickHeaders = (req: NextApiRequest, names: string[]) => {
  const headers = new Headers();
  for (const name of names) {
    const value = req.headers[name];
    if (typeof value === 'string') headers.set(name, value);
  }
  return headers;
};

const readBody = async (req: NextApiRequest, max = MAX_BODY_BYTES) => {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > max) {
      throw new CoreError(413, 'too_large', 'The request is too large.');
    }
    chunks.push(chunk);
  }
  return size ? Buffer.concat(chunks) : undefined;
};

const sendHead = (res: NextApiResponse, response: Response) => {
  res.statusCode = response.status;
  for (const name of RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value !== null) res.setHeader(name, value);
  }
};

const sendAnswer = (
  res: NextApiResponse,
  { response, body }: Awaited<ReturnType<typeof callCore>>
) => {
  sendHead(res, response);
  res.end(body);
};

const sendFile = async (res: NextApiResponse, response: Response) => {
  sendHead(res, response);
  const length = response.headers.get('content-length');
  // With the length, the browser sees that a file is not complete.
  if (length && !response.headers.get('content-encoding'))
    res.setHeader('content-length', length);
  if (!response.body) {
    res.end();
    return;
  }
  // The status is out now, so an error can only close the connection.
  await pipeline(
    Readable.fromWeb(response.body as Parameters<typeof Readable.fromWeb>[0]),
    res
  ).catch(() => res.destroy());
};

const forward = async (req: NextApiRequest, res: NextApiResponse) => {
  const method = req.method ?? '';
  if (!METHODS.includes(method)) {
    throw new CoreError(405, 'method_not_allowed', 'This method is not valid.');
  }
  // The path guard keeps the raw URL. Next.js removes a query value with the name "path".
  const { [RAW_URL]: rawUrl = req.url ?? '' } = req as { [RAW_URL]?: string };
  const path = corePath(rawUrl);
  if (
    method === 'POST' &&
    path !== null &&
    Object.hasOwn(WEBHOOK_HEADERS, path)
  ) {
    await limitAddress(req, res, 'core');
    const headers = pickHeaders(req, WEBHOOK_HEADERS[path]);
    const body = await readBody(req, MAX_WEBHOOK_BYTES);
    sendAnswer(res, await callWebhook(path, headers, body));
    return;
  }
  if (!hasGoodOrigin(req)) {
    throw new CoreError(
      403,
      'bad_origin',
      'This request is not from our site.'
    );
  }
  if (path === null) {
    sendBadPath(res);
    return;
  }
  // This is before the body, so a stranger cannot make the server hold large bodies.
  await limitAddress(req, res, 'core');
  const accountId = req.headers['x-account-id'] as string | undefined;
  const caller = await authorizeCore(req, accountId ?? null, path);
  await limitAccount(req, res, 'core', caller.userId);

  await checkTarget(caller, path);
  if (method === 'GET' && FILE_PATH.test(path)) {
    await sendFile(res, await callFile(caller, path));
    return;
  }

  const headers = pickHeaders(req, REQUEST_HEADERS);
  const body = await readBody(
    req,
    path.startsWith('/v1/list-audits?') ? MAX_LIST_BYTES : MAX_BODY_BYTES
  );
  const answer = await callCore(caller, path, {
    method,
    headers,
    body: ['GET', 'HEAD'].includes(method) ? undefined : body,
  });
  sendAnswer(res, answer);
};

export default async function handler(
  req: NextApiRequest,
  res: NextApiResponse
) {
  try {
    await forward(req, res);
  } catch (error) {
    sendApiError(res, error);
  }
}
