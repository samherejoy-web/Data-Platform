import { generateKeyPairSync, randomBytes, randomUUID } from 'node:crypto';

// Each test file gets a new key pair. No key is in the repository.
const { privateKey, publicKey } = generateKeyPairSync('ed25519');
const oneLine = (pem: string) => pem.trim().replace(/\n/g, '\\n');

process.env.PL_TOKEN_PRIVATE_KEY = oneLine(
  privateKey.export({ type: 'pkcs8', format: 'pem' }) as string
);
process.env.TEST_PUBLIC_KEY = oneLine(
  publicKey.export({ type: 'spki', format: 'pem' }) as string
);
process.env.PL_TOTP_KEY = randomBytes(32).toString('hex');
process.env.NEXTAUTH_SECRET = 'a-secret-for-tests-only';
process.env.NEXTAUTH_URL = 'http://web.example';
process.env.APP_URL = 'http://web.example';
process.env.PL_REDIS_URL ??= 'redis://127.0.0.1:6379/0';
// All test files use one address. Each file counts its own attempts, else they use up one limit.
process.env.PL_LIMIT_PREFIX = `${process.env.PL_LIMIT_PREFIX ?? ''}${randomUUID()}:`;
process.env.AUTH_PROVIDERS = 'credentials,saml,idp-initiated';
process.env.FEATURE_TEAM_DSYNC = 'true';

// The SSO library starts an interval that its close() does not stop. Without this, Jest does not
// exit when it runs all files in one process.
const every = global.setInterval;
global.setInterval = ((...args: Parameters<typeof every>) =>
  every(...args).unref()) as typeof every;
