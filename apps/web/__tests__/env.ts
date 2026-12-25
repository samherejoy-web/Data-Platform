import { generateKeyPairSync } from 'node:crypto';

// Each test file gets a new key pair. No key is in the repository.
const { privateKey, publicKey } = generateKeyPairSync('ed25519');
const oneLine = (pem: string) => pem.trim().replace(/\n/g, '\\n');

process.env.PL_TOKEN_PRIVATE_KEY = oneLine(
  privateKey.export({ type: 'pkcs8', format: 'pem' }) as string
);
process.env.TEST_PUBLIC_KEY = oneLine(
  publicKey.export({ type: 'spki', format: 'pem' }) as string
);
process.env.NEXTAUTH_SECRET = 'a-secret-for-tests-only';
process.env.NEXTAUTH_URL = 'http://web.example';
process.env.APP_URL = 'http://web.example';
process.env.PL_REDIS_URL ??= 'redis://127.0.0.1:6379/0';
process.env.AUTH_PROVIDERS = 'credentials,saml,idp-initiated';
process.env.FEATURE_TEAM_DSYNC = 'true';
