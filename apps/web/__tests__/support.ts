import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import saml from '@boxyhq/saml20';
import { apiResolver } from 'next/dist/server/api-utils/node/api-resolver';
import { prisma } from '@/lib/prisma';
import { close, listen, send } from './core/support';

const context = {
  previewModeId: '',
  previewModeEncryptionKey: '',
  previewModeSigningKey: '',
  dev: false,
};

export type CallOptions = {
  method?: string;
  query?: Record<string, string | string[]>;
  body?: unknown;
  cookie?: string;
  headers?: Record<string, string>;
};

// Runs one API route in a real server, with the request parser of Next.js.
export const call = async (route: object, options: CallOptions = {}) => {
  const server = http.createServer(
    (req, res) =>
      void apiResolver(req, res, { ...options.query }, route, context, false)
  );
  const port = await listen(server);
  try {
    const reply = await send(port, '/', {
      method: options.method,
      headers: {
        ...(options.body !== undefined && {
          'content-type': 'application/json',
        }),
        ...(options.cookie && { cookie: options.cookie }),
        origin: process.env.APP_URL,
        ...options.headers,
      },
      body:
        options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    let json: any;
    try {
      json = JSON.parse(reply.body);
    } catch {
      json = undefined;
    }
    return { ...reply, json };
  } finally {
    await close(server);
  }
};

export const confirmDomain = (teamId: string, domain: string) =>
  prisma.teamDomain.create({ data: { teamId, domain, confirmedBy: 'test' } });

// The metadata of a SAML identity provider that does not exist.
export const samlMetadata = (entityId: string) => {
  const directory = mkdtempSync(path.join(tmpdir(), 'prooflead-idp-'));
  const file = path.join(directory, 'cert');
  execFileSync(
    'openssl',
    [
      ...['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2'],
      ...['-subj', '/CN=idp.example', '-keyout', file + '.key', '-out', file],
    ],
    { stdio: 'ignore' }
  );
  const certificate = readFileSync(file, 'utf8');
  rmSync(directory, { recursive: true });
  return saml.createIdPMetadataXML({
    ssoUrl: 'https://idp.example/sso',
    entityId,
    x509cert: saml.stripCertHeaderAndFooter(certificate),
    wantAuthnRequestsSigned: false,
  });
};

// Loads a route for each request. A test can start before the route exists.
export const route = (name: string) => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return require(`pages/api/${name}`);
};
