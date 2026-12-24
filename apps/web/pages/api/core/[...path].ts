import type { NextApiRequest, NextApiResponse } from 'next';
import { CoreError, callCore } from '@/lib/core/client';
import { hasGoodOrigin } from '@/lib/core/origin';

// The proxy sends the body without changes, so Next.js must not read it.
export const config = { api: { bodyParser: false } };

const PREFIX = '/api/core';
const METHODS = ['GET', 'HEAD', 'POST', 'PATCH', 'PUT', 'DELETE'];
const MAX_BODY_BYTES = 2 * 1024 * 1024;
// Only these headers pass. So cookies, tokens and forwarding headers never do.
const REQUEST_HEADERS = ['accept', 'content-type', 'x-account-id'];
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

const badPath = () => new CoreError(400, 'bad_path', 'This path is not valid.');

// Uses the raw URL, because a parsed URL does not show "..", "//" or an encoded slash.
const corePath = (url: string) => {
  const [raw] = url.split('?', 1);
  const path = raw.slice(PREFIX.length);
  let decoded: string;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    throw badPath();
  }
  const segments = decoded.split('/').slice(1);
  const bad =
    !raw.startsWith(`${PREFIX}/`) ||
    segments[0] === '' ||
    decoded.includes('//') ||
    decoded.includes('..') ||
    segments.includes('.') ||
    // %25 can hide a second encoding.
    /%(2f|5c|25)/i.test(path) ||
    // eslint-disable-next-line no-control-regex
    /[\\\u0000-\u001f\u007f]/.test(decoded);
  if (bad) {
    throw badPath();
  }
  return path + url.slice(raw.length);
};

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
  const path = corePath(req.url ?? '');
  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = req.headers[name];
    if (typeof value === 'string') headers.set(name, value);
  }
  const body = await readBody(req);
  const { response, body: answer } = await callCore(req, path, {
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
    // Do not log or return the cause. It can hold personal data.
    const { status, code, message, fields } =
      error instanceof CoreError
        ? error
        : new CoreError(500, 'internal_error', 'Something went wrong.');
    if (!(error instanceof CoreError)) {
      console.error('core proxy fault', (error as Error)?.name);
    }
    res.statusCode = status;
    res.setHeader('content-type', 'application/json');
    res.end(JSON.stringify({ error: { code, message, fields } }));
  }
}
