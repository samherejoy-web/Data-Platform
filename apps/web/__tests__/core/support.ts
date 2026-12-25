import { randomBytes, randomUUID } from 'node:crypto';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { Role } from '@prisma/client';
import handler from 'pages/api/core/[...path]';
import { prisma } from '@/lib/prisma';
import { hashToken } from '@/lib/session-adapter';

export const listen = async (server: http.Server) => {
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return (server.address() as AddressInfo).port;
};

export const close = (server: http.Server) => {
  server.closeAllConnections();
  return new Promise((resolve) => server.close(resolve));
};

// Runs the route in a plain server. Next.js adds the parsed cookies in the same way.
export const createProxy = () =>
  http.createServer((req, res) => {
    const cookies = Object.fromEntries(
      (req.headers.cookie ?? '')
        .split('; ')
        .filter(Boolean)
        .map((item) => [
          item.slice(0, item.indexOf('=')),
          item.slice(item.indexOf('=') + 1),
        ])
    );
    void handler(Object.assign(req, { cookies, query: {} }) as any, res as any);
  });

export const createUser = () =>
  prisma.user.create({
    data: { name: 'Test User', email: `${randomUUID()}@company.example` },
  });

export const createTeam = () =>
  prisma.team.create({ data: { name: 'Test Team', slug: randomUUID() } });

export const addMember = (teamId: string, userId: string, role: Role) =>
  prisma.teamMember.create({ data: { teamId, userId, role } });

export const sessionCookie = async (userId: string) => {
  const token = randomBytes(32).toString('hex');
  await prisma.session.create({
    data: {
      userId,
      sessionToken: hashToken(token),
      expires: new Date(Date.now() + 60 * 60 * 1000),
    },
  });
  return `next-auth.session-token=${token}`;
};

export type Reply = {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: string;
};

// http.request sends the path without changes. fetch would remove "..".
export const send = (
  port: number,
  path: string,
  options: { method?: string; headers?: object; body?: string } = {}
) =>
  new Promise<Reply>((resolve, reject) => {
    const request = http.request(
      {
        host: '127.0.0.1',
        port,
        path,
        method: options.method ?? 'GET',
        // Node.js does not add the length for DELETE.
        headers: {
          ...(options.body && {
            'content-length': Buffer.byteLength(options.body),
          }),
          ...options.headers,
        },
      },
      (response) => {
        let body = '';
        response.setEncoding('utf8');
        response.on('data', (chunk) => (body += chunk));
        response.on('end', () =>
          resolve({
            status: response.statusCode as number,
            headers: response.headers,
            body,
          })
        );
      }
    );
    request.on('error', reject);
    request.end(options.body);
  });
