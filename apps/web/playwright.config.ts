import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { type PlaywrightTestConfig, devices } from '@playwright/test';

// Run the tests with scripts/with-test-db.mjs, which sets DATABASE_URL.
const port = process.env.E2E_PORT ?? '3100';
const appUrl = `http://localhost:${port}`;
process.env.APP_URL = appUrl;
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
    command:
      'cp -r public .next/standalone/ && cp -r .next/static .next/standalone/.next/ && exec node .next/standalone/server.js',
    url: `${appUrl}/api/health`,
    reuseExistingServer: false,
    env: {
      PORT: port,
      HOSTNAME: '127.0.0.1',
      APP_URL: appUrl,
      NEXTAUTH_URL: appUrl,
      NEXTAUTH_SECRET: randomBytes(32).toString('hex'),
      // Nothing listens on this port.
      PL_CORE_URL: 'http://127.0.0.1:1',
      PL_TOKEN_PRIVATE_KEY: generateKeyPairSync('ed25519').privateKey.export({
        type: 'pkcs8',
        format: 'pem',
      }) as string,
      SMTP_HOST: '127.0.0.1',
      SMTP_PORT: process.env.E2E_SMTP_PORT ?? '1025',
      SMTP_FROM: 'ProofLead <no-reply@prooflead.example>',
      AUTH_PROVIDERS: 'credentials,saml,idp-initiated',
      CONFIRM_EMAIL: 'true',
      SECURITY_HEADERS_ENABLED: 'true',
    },
  },
  use: { baseURL: appUrl, trace: 'off' },
  testDir: './tests/e2e',
};

export default config;
