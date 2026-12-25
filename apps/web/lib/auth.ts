import { randomBytes, scrypt, timingSafeEqual } from 'node:crypto';
import env from './env';
import { ApiError } from './errors';
import type { AUTH_PROVIDER } from 'types';

// scrypt runs outside the main thread, so a password check does not stop the other requests.
// One check uses 32 MB. These numbers are one of the settings that OWASP gives.
const PREFIX = 'scrypt:15:8:3';
const COST = { N: 2 ** 15, r: 8, p: 3, maxmem: 64 * 1024 * 1024 };
const MAX_RUNNING = 2;
const MAX_WAITING = 50;
// Without this limit, one visitor could fill all places, and then nobody could sign in.
export const PLACES_PER_ADDRESS = 5;

let running = 0;
const waiting: (() => void)[] = [];
const places = new Map<string, number>();

const busy = () => new ApiError(503, 'Too many people sign in now. Try again.');

const derive = async (password: string, salt: Buffer) => {
  if (running < MAX_RUNNING) {
    running++;
  } else {
    if (waiting.length >= MAX_WAITING) {
      throw busy();
    }
    // The check that ends gives its place to this one.
    await new Promise<void>((resolve) => waiting.push(resolve));
  }
  try {
    return await new Promise<Buffer>((resolve, reject) =>
      scrypt(password, salt, 32, COST, (error, key) =>
        error ? reject(error) : resolve(key)
      )
    );
  } finally {
    const next = waiting.shift();
    if (next) next();
    else running--;
  }
};

// `address` is the address of the visitor.
const deriveFor = async (
  address: string | undefined,
  password: string,
  salt: Buffer
) => {
  if (address === undefined) return derive(password, salt);
  const used = places.get(address) ?? 0;
  if (used >= PLACES_PER_ADDRESS) throw busy();
  places.set(address, used + 1);
  try {
    return await derive(password, salt);
  } finally {
    const left = places.get(address)! - 1;
    if (left) places.set(address, left);
    else places.delete(address);
  }
};

export async function hashPassword(password: string, address?: string) {
  const salt = randomBytes(16);
  const key = await deriveFor(address, password, salt);
  return [PREFIX, salt.toString('hex'), key.toString('hex')].join(':');
}

// Without a hash, the check takes the same time and fails. So the time of the answer does not show
// if the account exists.
export async function verifyPassword(
  password: string,
  hash: string | null | undefined,
  address?: string
) {
  const known = hash?.startsWith(`${PREFIX}:`);
  const [salt, key] = known
    ? (hash as string)
        .slice(PREFIX.length + 1)
        .split(':')
        .map((part) => Buffer.from(part, 'hex'))
    : [randomBytes(16), Buffer.alloc(32)];
  const found = await deriveFor(address, password, salt);
  return Boolean(
    known && key?.length === found.length && timingSafeEqual(found, key)
  );
}

export function isAuthProviderEnabled(provider: AUTH_PROVIDER) {
  return env.authProviders.includes(provider);
}

export function authProviderEnabled() {
  return {
    github: isAuthProviderEnabled('github'),
    google: isAuthProviderEnabled('google'),
    email: isAuthProviderEnabled('email'),
    saml: isAuthProviderEnabled('saml'),
    credentials: isAuthProviderEnabled('credentials'),
  };
}
