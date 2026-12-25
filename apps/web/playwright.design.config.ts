import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { type PlaywrightTestConfig, devices } from '@playwright/test';

// The tests of the design preview page. They need a build, but no database.
const port = Number(process.env.DESIGN_PORT ?? 3200);
const url = (offset: number) => `http://localhost:${port + offset}`;
process.env.DESIGN_CLOSED_URL = url(1);

const server = (offset: number, preview: string) => ({
  command:
    'cp -r public .next/standalone/ && cp -r .next/static .next/standalone/.next/ && exec node .next/standalone/server.js',
  url: `${url(offset)}/auth/login`,
  reuseExistingServer: false,
  env: {
    PORT: String(port + offset),
    HOSTNAME: '127.0.0.1',
    APP_URL: url(offset),
    NEXTAUTH_URL: url(offset),
    NEXTAUTH_SECRET: randomBytes(32).toString('hex'),
    // The server does not start without these two keys.
    PL_TOTP_KEY: randomBytes(32).toString('hex'),
    PL_TOKEN_PRIVATE_KEY: generateKeyPairSync('ed25519').privateKey.export({
      type: 'pkcs8',
      format: 'pem',
    }) as string,
    // Nothing listens on this port.
    DATABASE_URL: 'postgresql://nobody@127.0.0.1:1/none',
    SECURITY_HEADERS_ENABLED: 'true',
    DESIGN_PREVIEW: preview,
  },
});

const config: PlaywrightTestConfig = {
  testDir: './tests/design',
  workers: 1,
  reporter: 'list',
  webServer: [server(0, '1'), server(1, '')],
  use: { ...devices['Desktop Chrome'], baseURL: url(0), trace: 'off' },
};

export default config;
