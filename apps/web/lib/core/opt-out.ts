import { type Caller, CoreError, callCore } from './client';

// The opt-out page has no user. The core service accepts only this name for its two routes.
const PAGE: Caller = {
  userId: 'system:opt-out',
  accountId: null,
  role: null,
  staff: null,
  mfa: false,
};

const post = async (path: string, value: object) => {
  const { response, body } = await callCore(PAGE, `/v1/opt-out${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(value),
  });
  const data = body.length ? JSON.parse(body.toString()) : undefined;
  if (!response.ok) {
    const { code, message, fields } = data.error;
    throw new CoreError(response.status, code, message, fields);
  }
  return data;
};

/** Gives the token for the link in the email. Never send it to the browser. */
export const askOptOut = async (email: string): Promise<string> =>
  (await post('', { email })).token;

export const confirmOptOut = (token: string): Promise<void> =>
  post('/confirm', { token });
