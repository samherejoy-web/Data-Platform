/** The requests of the staff pages, from the browser. */

export class RequestError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
    /** The seconds to wait before the next request, or 0. */
    readonly retryAfter = 0
  ) {
    super(message);
  }
}

const FAILED = 'This did not work. Try again.';

/** Sends a request and gives its answer. An error is always a RequestError. */
export const send = async (url: string, init?: RequestInit) => {
  const response = await fetch(url, init).catch(() => {
    throw new RequestError(0, 'offline', FAILED);
  });
  const text = await response.text();
  let answer: any;
  try {
    answer = text ? JSON.parse(text) : undefined;
  } catch {
    throw new RequestError(response.status, 'bad_answer', FAILED);
  }
  if (response.ok) return answer;
  const { code = 'unknown', message = FAILED, fields } = answer?.error ?? {};
  // The second factor or the login has ended. The page cannot do more.
  if (code === 'mfa_required') window.location.assign('/admin/security');
  if (response.status === 401) window.location.assign('/auth/login');
  // The header can also have a date, and that gives 0.
  const wait = Number(response.headers.get('retry-after')) || 0;
  throw new RequestError(response.status, code, message, fields, wait);
};

const CORE = '/api/core/v1/admin';

/** Calls the core service through the proxy. `path` is the part after /v1/admin. */
export const core = <T>(
  path: string,
  method = 'GET',
  body?: unknown
): Promise<T> =>
  send(`${CORE}${path}`, {
    method,
    ...(body !== undefined && {
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });

/** The body is the file itself. */
export const uploadAsset = (file: File): Promise<{ key: string }> =>
  send(`${CORE}/brand/assets`, {
    method: 'POST',
    headers: { 'content-type': 'application/octet-stream' },
    body: file,
  });

/** The logo of a company. The body is the image itself. */
export const sendLogo = (
  company: string,
  file: File
): Promise<{ key: string }> =>
  send(`${CORE}/companies/${company}/logo`, {
    method: 'PUT',
    headers: { 'content-type': 'application/octet-stream' },
    body: file,
  });

/** Sends one part of a file. The body is the part itself. */
export const uploadPart = (
  path: string,
  part: Blob,
  signal?: AbortSignal
): Promise<undefined> =>
  send(`${CORE}${path}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/octet-stream' },
    body: part,
    signal,
  });

/** Sends a part of a list. The body is text, and the core service does not store it. */
export const sendLines = <T>(path: string, lines: string[]): Promise<T> =>
  send(`${CORE}${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/octet-stream' },
    body: lines.join('\n'),
  });

/** Calls a staff route of the web app. */
export const staffData = async <T>(path: string): Promise<T> =>
  (await send(`/api/staff${path}`)).data;

export const isConflict = (error: unknown) =>
  error instanceof RequestError && error.code === 'version_conflict';

/** The text of an error for a dialog that has no place for the errors of single fields. */
export const textOf = (error: unknown) => {
  if (!(error instanceof RequestError)) return FAILED;
  return Object.values(error.fields)[0] ?? error.message;
};
