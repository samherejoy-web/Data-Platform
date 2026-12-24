/* A small SAML identity provider in this file replaces a real one. */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';
import saml from '@boxyhq/saml20';
import { expect, test } from '@playwright/test';
import { LoginPage } from './support/fixtures';
import { team, user } from './support/helper';

const ENTITY_ID = 'https://idp.company.example/entity';
let idp: http.Server;
let metadataUrl: string;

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
  idp = http.createServer(async (req, res) => {
    const url = new URL(req.url as string, origin);
    if (url.pathname === '/metadata') {
      res.setHeader('content-type', 'text/xml');
      res.end(
        saml.createIdPMetadataXML({
          ssoUrl: `${origin}/sso`,
          entityId: ENTITY_ID,
          x509cert: saml.stripCertHeaderAndFooter(keys.publicKey),
          wantAuthnRequestsSigned: false,
        })
      );
      return;
    }
    const request = await saml.parseSAMLRequest(
      await saml.decodeBase64(
        url.searchParams.get('SAMLRequest') as string,
        true
      ),
      false
    );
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
          value: url.searchParams.get('RelayState') as string,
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
  metadataUrl = `${origin}/metadata`;
});

test.afterAll(() => {
  idp.closeAllConnections();
  idp.close();
});

test('sign in with single sign-on', async ({ page }) => {
  const loginPage = new LoginPage(page);
  await loginPage.goto();
  await loginPage.credentialLogin(user.email, user.password);
  await loginPage.loggedInCheck(team.slug);

  await page.goto(`/teams/${team.slug}/sso`);
  await page.getByRole('button', { name: 'New Connection' }).click();
  await page.getByLabel('Metadata URL').fill(metadataUrl);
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
