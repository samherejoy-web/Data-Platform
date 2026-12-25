import { createHmac } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { type RedisClientType, createClient } from 'redis';
import { clientAddress } from './client-address';
import { ApiError } from './errors';

type Limit = { max: number; seconds: number };

// `pair` counts one account from one address.
type Limits = { pair?: Limit; address?: Limit; account?: Limit };

const MINUTE = 60;
const HOUR = 60 * MINUTE;

// All limits of the web app. The account of `login` is high, because a stranger can use it up
// and then the owner must wait also.
export const LIMITS = {
  login: {
    pair: { max: 5, seconds: 15 * MINUTE },
    address: { max: 100, seconds: 15 * MINUTE },
    account: { max: 200, seconds: HOUR },
  },
  join: {
    address: { max: 30, seconds: HOUR },
    account: { max: 5, seconds: HOUR },
  },
  forgot: {
    address: { max: 30, seconds: HOUR },
    account: { max: 5, seconds: HOUR },
  },
  resend: {
    address: { max: 30, seconds: HOUR },
    account: { max: 5, seconds: HOUR },
  },
  // The sign-in with a link by email.
  magic: {
    address: { max: 30, seconds: HOUR },
    account: { max: 5, seconds: HOUR },
  },
  reset: { address: { max: 30, seconds: 15 * MINUTE } },
  password: { account: { max: 10, seconds: 15 * MINUTE } },
  sso: {
    address: { max: 100, seconds: 15 * MINUTE },
    account: { max: 20, seconds: 15 * MINUTE },
  },
  // Making an invitation, and opening one with its token.
  invite: { account: { max: 50, seconds: HOUR } },
  invitation: { address: { max: 100, seconds: 15 * MINUTE } },
  core: {
    address: { max: 3000, seconds: MINUTE },
    account: { max: 600, seconds: MINUTE },
  },
} satisfies Record<string, Limits> as Record<LimitName, Limits>;

type LimitName =
  | 'login'
  | 'join'
  | 'forgot'
  | 'resend'
  | 'magic'
  | 'reset'
  | 'password'
  | 'sso'
  | 'invite'
  | 'invitation'
  | 'core';

const TIMEOUT_MS = 500;
const PAUSE_MS = 5000;

// One connection for the server, also when Next.js loads this module more than once.
const shared = global as {
  valkey?: { client: RedisClientType; connected: Promise<unknown> };
};
let pausedUntil = 0;

const connect = () => {
  if (!shared.valkey) {
    const client: RedisClientType = createClient({
      url: process.env.PL_REDIS_URL,
      disableOfflineQueue: true,
      socket: { connectTimeout: 2000 },
    });
    // `withValkey` writes the fault to the log.
    client.on('error', () => undefined);
    const connected = client.connect().catch(() => undefined);
    shared.valkey = { client, connected };
  }
  return shared.valkey;
};

// If Valkey does not answer, the web app works without limits. The log shows this.
const withValkey = async <T>(
  work: (valkey: RedisClientType) => Promise<T>
): Promise<T | undefined> => {
  if (Date.now() < pausedUntil) return undefined;
  let timer: NodeJS.Timeout | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('timeout')), TIMEOUT_MS);
  });
  try {
    const { client, connected } = connect();
    if (!client.isReady) await Promise.race([connected, timeout]);
    return await Promise.race([work(client), timeout]);
  } catch (error) {
    pausedUntil = Date.now() + PAUSE_MS;
    console.error('rate limit is off, no Valkey', (error as Error)?.name);
    return undefined;
  } finally {
    clearTimeout(timer);
  }
};

export const closeLimits = async () => {
  await shared.valkey?.client.disconnect().catch(() => undefined);
  shared.valkey = undefined;
};

// The key has a hash, so Valkey does not hold emails or addresses.
const keyOf = (name: LimitName, kind: string, value: string) =>
  `${process.env.PL_LIMIT_PREFIX ?? ''}web-limit:${name}:${kind}:` +
  createHmac('sha256', process.env.NEXTAUTH_SECRET as string)
    .update(value.toLowerCase())
    .digest('hex');

const pairOf = (req: IncomingMessage, account: string) =>
  `${clientAddress(req)} ${account}`;

const count = async (
  res: ServerResponse,
  setting: Limit | undefined,
  key: string
) => {
  if (!setting) return;
  const answer = await withValkey((valkey) =>
    valkey.multi().incr(key).expire(key, setting.seconds, 'NX').ttl(key).exec()
  );
  if (answer && Number(answer[0]) > setting.max) {
    res.setHeader('Retry-After', Math.max(1, Number(answer[2])));
    throw new ApiError(429, 'Too many attempts. Try again later.');
  }
};

export const limitAddress = (
  req: IncomingMessage,
  res: ServerResponse,
  name: LimitName
) =>
  count(res, LIMITS[name].address, keyOf(name, 'address', clientAddress(req)));

export const limitAccount = async (
  req: IncomingMessage,
  res: ServerResponse,
  name: LimitName,
  account: string
) => {
  await count(
    res,
    LIMITS[name].pair,
    keyOf(name, 'pair', pairOf(req, account))
  );
  await count(res, LIMITS[name].account, keyOf(name, 'account', account));
};

// Counts one attempt and throws 429 above the limit. `account` is an email or a user ID.
// After a refusal, the next counters stay the same. So one address cannot use up the limit of an
// account.
export const limit = async (
  req: IncomingMessage,
  res: ServerResponse,
  name: LimitName,
  account?: string
) => {
  await limitAddress(req, res, name);
  if (account) await limitAccount(req, res, name, account);
};

// Call this after a correct password.
export const clearLoginLimit = (req: IncomingMessage, email: string) =>
  withValkey((valkey) =>
    valkey.del(keyOf('login', 'pair', pairOf(req, email)))
  );
