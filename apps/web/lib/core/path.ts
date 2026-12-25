import type { ServerResponse } from 'node:http';

export const PREFIX = '/api/core';
// The request holds its raw URL under this key. See path-guard.ts.
export const RAW_URL = Symbol.for('prooflead.rawUrl');

// Returns the path for the core service, or null if the path is not safe.
// Uses the raw URL, because a parsed URL does not show "..", "//" or an encoded slash.
export const corePath = (url: string): string | null => {
  const [raw] = url.split('?', 1);
  const path = raw.slice(PREFIX.length);
  let decoded: string;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    return null;
  }
  const bad =
    !raw.startsWith(`${PREFIX}/`) ||
    path === '/' ||
    decoded.includes('//') ||
    decoded.includes('..') ||
    decoded.split('/').includes('.') ||
    // %25 can hide a second encoding.
    /%(2f|5c|25)/i.test(path) ||
    // eslint-disable-next-line no-control-regex
    /[\\\u0000-\u001f\u007f]/.test(decoded);
  return bad ? null : path + url.slice(raw.length);
};

export const sendError = (
  res: ServerResponse,
  status: number,
  code: string,
  message: string,
  fields: Record<string, string> = {}
) => {
  res.statusCode = status;
  res.setHeader('content-type', 'application/json');
  res.end(JSON.stringify({ error: { code, message, fields } }));
};

export const sendBadPath = (res: ServerResponse) =>
  sendError(res, 400, 'bad_path', 'This path is not valid.');
