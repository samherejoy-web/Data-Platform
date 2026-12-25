import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { type PlaywrightTestConfig, devices } from '@playwright/test';

// Run the tests with scripts/with-test-db.mjs, which sets DATABASE_URL.
const port = process.env.E2E_PORT ?? '3100';
const corePort = process.env.E2E_CORE_PORT ?? '3199';
const appUrl = `http://localhost:${port}`;
process.env.APP_URL = appUrl;
process.env.E2E_CORE_PORT = corePort;
// The tests read this file again in their own process, and they need the same key.
process.env.E2E_TOKEN_KEY ??= generateKeyPairSync('ed25519').privateKey.export({
  type: 'pkcs8',
  format: 'pem',
}) as string;
process.env.E2E_MAIL_URL ??= 'http://127.0.0.1:8025';

const config: PlaywrightTestConfig = {
  // All tests use one database, and some tests need the result of the test before.
  workers: 1,
  timeout: 40_000,
  expect: { timeout: 10_000 },
  projects: [
    { name: 'setup', testMatch: 'support/*.setup.ts' },
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      dependencies: ['setup'],
    },
  ],
  reporter: 'list',
  webServer: {
    // The same files as in the container image.
    command: 'exec sh scripts/start.sh',
    url: `${appUrl}/api/health`,
    reuseExistingServer: false,
    env: {
      PORT: port,
      APP_URL: appUrl,
      NEXTAUTH_URL: appUrl,
      NEXTAUTH_SECRET: randomBytes(32).toString('hex'),
      // flow.spec.ts starts a small server on this port, and admin.spec.ts the real service.
      PL_CORE_URL: `http://127.0.0.1:${corePort}`,
      PL_TOKEN_PRIVATE_KEY: process.env.E2E_TOKEN_KEY,
      PL_TOTP_KEY: randomBytes(32).toString('hex'),
      SMTP_HOST: '127.0.0.1',
      SMTP_PORT: process.env.E2E_SMTP_PORT ?? '1025',
      SMTP_FROM: 'ProofLead <no-reply@prooflead.example>',
      PL_REDIS_URL: process.env.PL_REDIS_URL ?? 'redis://127.0.0.1:6379/0',
      AUTH_PROVIDERS: 'credentials,saml,idp-initiated',
      FEATURE_TEAM_DSYNC: 'true',
      // These two put the billing page on. No test calls Stripe.
      STRIPE_SECRET_KEY: 'unused',
      STRIPE_WEBHOOK_SECRET: 'unused',
      CONFIRM_EMAIL: 'true',
      SECURITY_HEADERS_ENABLED: 'true',
    },
  },
  use: { baseURL: appUrl, trace: 'off' },
  testDir: './tests/e2e',
};

export default config;
