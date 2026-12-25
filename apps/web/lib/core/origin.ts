import type { IncomingMessage } from 'node:http';

const SAFE_METHODS = ['GET', 'HEAD'];

// A request that changes data must come from our own pages. This stops CSRF.
export const hasGoodOrigin = (req: IncomingMessage) =>
  SAFE_METHODS.includes(req.method ?? '') ||
  req.headers.origin === new URL(process.env.APP_URL as string).origin;
