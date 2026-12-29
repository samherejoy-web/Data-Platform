/* A small SAML identity provider in this file replaces a real one. */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import saml from '@boxyhq/saml20';
import { expect, test } from '@playwright/test';
import { prisma } from '@/lib/prisma';
import { LoginPage } from './support/fixtures';
import { team, user } from './support/helper';

const ENTITY_ID = 'https://idp.company.example/entity';
// The later tests use the connection of the first test.
test.describe.configure({ mode: 'serial' });

let idp: http.Server;
let metadata: string;
let startUrl: string;

const makeCertificate = () => {
  const directory = mkdtempSync(path.join(tmpdir(), 'prooflead-idp-'));
  const file = (name: string) => path.join(directory, name);
  execFileSync(
    'openssl',
    [
      ...['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2'],
      ...['-subj', '/CN=idp.company.example'],
      ...['-keyout', file('key'), '-out', file('cert')],
    ],
    { stdio: 'ignore' }
  );
  const pair = {
    privateKey: readFileSync(file('key'), 'utf8'),
    publicKey: readFileSync(file('cert'), 'utf8'),
  };
  rmSync(directory, { recursive: true });
  return pair;
};

test.beforeAll(async () => {
  const keys = makeCertificate();
  let origin = '';
  // Answers a request of our app, or starts the sign-in without one at /start.
  idp = http.createServer(async (req, res) => {
    const url = new URL(req.url as string, origin);
    const samlRequest = url.searchParams.get('SAMLRequest');
    const request = samlRequest
      ? await saml.parseSAMLRequest(
          await saml.decodeBase64(samlRequest, true),
          false
        )
      : {
          id: undefined,
          audience: process.env.APP_URL,
          acsUrl: `${process.env.APP_URL}/api/oauth/saml`,
        };
    const response = await saml.createSAMLResponse({
      audience: request.audience,
      issuer: ENTITY_ID,
      acsUrl: request.acsUrl,
      requestId: request.id,
      claims: {
        email: user.email,
        raw: {
          id: 'idp-user-1',
          email: user.email,
          firstName: 'Jackson',
          lastName: 'Example',
        },
      },
      ...keys,
    });
    res.setHeader('content-type', 'text/html');
    res.end(
      saml.createPostForm(request.acsUrl, [
        {
          name: 'RelayState',
          value: url.searchParams.get('RelayState') ?? '',
        },
        {
          name: 'SAMLResponse',
          value: Buffer.from(response).toString('base64'),
        },
      ])
    );
  });
  await new Promise<void>((resolve) => idp.listen(0, '127.0.0.1', resolve));
  origin = `http://localhost:${(idp.address() as AddressInfo).port}`;
  startUrl = `${origin}/start`;
  metadata = saml.createIdPMetadataXML({
    ssoUrl: `${origin}/sso`,
    entityId: ENTITY_ID,
    x509cert: saml.stripCertHeaderAndFooter(keys.publicKey),
    wantAuthnRequestsSigned: false,
  });
});

test.afterAll(() => {
  idp.closeAllConnections();
  idp.close();
});

// Does the work of the command in scripts/team-domain.mjs. __tests__/sso.spec.ts runs the command.
const confirmDomain = async () => {
  const { id } = await prisma.team.findUniqueOrThrow({
    where: { slug: team.slug },
  });
  await prisma.teamDomain.create({
    data: { domain: 'company.example', teamId: id, confirmedBy: 'test' },
  });
};

test('sign in with single sign-on', async ({ page }) => {
  const loginPage = new LoginPage(page);
  await loginPage.goto();
  await loginPage.credentialLogin(user.email, user.password);
  await loginPage.loggedInCheck(team.slug);

  await page.goto(`/teams/${team.slug}/sso`);
  await page.getByRole('button', { name: 'New Connection' }).click();
  await page.getByLabel('Raw IdP XML').fill(metadata);
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('confirm your email domain')).toBeVisible();

  await confirmDomain();
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(
    page.getByText('SAML connection created successfully.')
  ).toBeVisible();

  await loginPage.logout(user.name);
  await page.getByRole('link', { name: 'Continue with SSO' }).click();
  await page.getByPlaceholder('user@company.example').fill(user.email);
  await page.getByRole('button', { name: 'Continue with SSO' }).click();
  await loginPage.loggedInCheck(team.slug);
});

test('sign in from the identity provider', async ({ page }) => {
  await page.goto(startUrl);
  // The page names the account and asks, because a stranger can send such a link.
  await page.getByRole('button', { name: `Sign in as ${user.email}` }).click();
  await new LoginPage(page).loggedInCheck(team.slug);
});

test('the team comes from the connection, not from the address', async ({
  page,
}) => {
  const other = await prisma.team.create({
    data: { name: 'Other', slug: `other-${Date.now()}` },
  });
  const loginPage = new LoginPage(page);
  await loginPage.goto();
  await loginPage.credentialLogin(user.email, user.password);
  await loginPage.loggedInCheck(team.slug);
  const [connection] = await page.evaluate(
    async (slug) => (await fetch(`/api/teams/${slug}/sso`)).json(),
    team.slug
  );

  // The connection of this team, with the name of the other team.
  const params = new URLSearchParams({
    client_id: connection.clientID,
    tenant: other.id,
    redirect_uri: `${process.env.APP_URL}/auth/sso`,
    response_type: 'code',
    state: 'state',
  });
  const answered = page.waitForRequest(/[?&]code=/);
  await page.goto(`/api/oauth/authorize?${params}`);
  const code = new URL((await answered).url()).searchParams.get('code');

  const token = await page.request.post('/api/oauth/token', {
    form: {
      grant_type: 'authorization_code',
      client_id: 'dummy',
      client_secret: 'dummy',
      redirect_uri: `${process.env.APP_URL}/auth/sso`,
      code: code as string,
    },
  });
  const { access_token } = await token.json();
  const profile = await page.request.get('/api/oauth/userinfo', {
    headers: { authorization: `Bearer ${access_token}` },
  });
  expect((await profile.json()).requested).toEqual({
    tenant: connection.tenant,
    connection: connection.clientID,
  });
});

test('delete the connection, and then the sign-in fails', async ({ page }) => {
  const loginPage = new LoginPage(page);
  await loginPage.goto();
  await loginPage.credentialLogin(user.email, user.password);
  await loginPage.loggedInCheck(team.slug);

  await page.goto(`/teams/${team.slug}/sso`);
  await page.getByRole('row').nth(1).getByRole('button').first().click();
  await page.getByRole('button', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Confirm' }).click();
  await expect(
    page.getByText('SAML connection deleted successfully.')
  ).toBeVisible();

  await loginPage.logout(user.name);
  await page.getByRole('link', { name: 'Continue with SSO' }).click();
  await page.getByPlaceholder('user@company.example').fill(user.email);
  await page.getByRole('button', { name: 'Continue with SSO' }).click();
  await expect(page.getByText('not available for this email')).toBeVisible();
});
