import type { NextApiRequest, NextApiResponse } from 'next';
import { sendApiError } from '@/lib/api';
import { CoreError, authorizeCore, callCore } from '@/lib/core/client';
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

const readBody = async (req: NextApiRequest) => {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      throw new CoreError(413, 'too_large', 'The request is too large.');
    }
    chunks.push(chunk);
  }
  return size ? Buffer.concat(chunks) : undefined;
};

const forward = async (req: NextApiRequest, res: NextApiResponse) => {
  const method = req.method ?? '';
  if (!METHODS.includes(method)) {
    throw new CoreError(405, 'method_not_allowed', 'This method is not valid.');
  }
  if (!hasGoodOrigin(req)) {
    throw new CoreError(
      403,
      'bad_origin',
      'This request is not from our site.'
    );
  }
  // The path guard keeps the raw URL. Next.js removes a query value with the name "path".
  const { [RAW_URL]: rawUrl = req.url ?? '' } = req as { [RAW_URL]?: string };
  const path = corePath(rawUrl);
  if (path === null) {
    sendBadPath(res);
    return;
  }
  // This is before the body, so a stranger cannot make the server hold large bodies.
  await limitAddress(req, res, 'core');
  const accountId = req.headers['x-account-id'] as string | undefined;
  const caller = await authorizeCore(req, accountId ?? null, path);
  await limitAccount(req, res, 'core', caller.userId);

  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = req.headers[name];
    if (typeof value === 'string') headers.set(name, value);
  }
  const body = await readBody(req);
  const { response, body: answer } = await callCore(caller, path, {
    method,
    headers,
    body: ['GET', 'HEAD'].includes(method) ? undefined : body,
  });
  res.statusCode = response.status;
  for (const name of RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value !== null) res.setHeader(name, value);
  }
  res.end(answer);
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
