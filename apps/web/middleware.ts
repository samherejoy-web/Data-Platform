import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';

import env from './lib/env';

const usesRecaptcha = Boolean(env.recaptcha.siteKey && env.recaptcha.secretKey);

// Constants for security headers
const SECURITY_HEADERS = {
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'geolocation=(), microphone=()',
  // The frame of reCAPTCHA does not have the header that this policy needs.
  ...(!usesRecaptcha && { 'Cross-Origin-Embedder-Policy': 'require-corp' }),
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-site',
};

const RECAPTCHA_HOSTS = usesRecaptcha
  ? ['https://www.google.com', 'https://www.gstatic.com']
  : [];

// Only the pay page loads the checkout of Razorpay. A normal link keeps the policy of the first
// page, so the browser must load the pay page as a new document.
const PAY_PATH = /^\/teams\/[^/]+\/pay$/;
const PAY_HOSTS = [
  'https://checkout.razorpay.com',
  'https://api.razorpay.com',
  'https://cdn.razorpay.com',
];
const PAY_HEADERS = {
  // The script of Razorpay does not have the header that this policy needs.
  'Cross-Origin-Embedder-Policy': 'unsafe-none',
  // A bank can open its own window.
  'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
};

// Generate CSP
const generateCSP = (pays: boolean): string => {
  const payHosts = pays ? PAY_HOSTS : [];
  const policies = {
    'default-src': ["'self'"],
    'img-src': ["'self'", 'data:', ...payHosts],
    // Next.js puts no inline script in these pages, so a nonce or a hash is not necessary.
    'script-src': [
      "'self'",
      // Only the development server of Next.js needs this.
      ...(process.env.NODE_ENV === 'development' ? ["'unsafe-eval'"] : []),
      ...RECAPTCHA_HOSTS,
      ...payHosts,
    ],
    // The brand colours are in a style attribute. The messages and dialogs add a style element.
    'style-src': ["'self'", "'unsafe-inline'"],
    'connect-src': [
      "'self'",
      ...RECAPTCHA_HOSTS,
      ...payHosts,
      ...(pays ? ['https://lumberjack.razorpay.com'] : []),
    ],
    'frame-src': ["'self'", ...RECAPTCHA_HOSTS, ...payHosts],
    'font-src': ["'self'"],
    'object-src': ["'none'"],
    'base-uri': ["'none'"],
    'form-action': ["'self'"],
    'frame-ancestors': ["'none'"],
  };

  return Object.entries(policies)
    .map(([key, values]) => `${key} ${values.join(' ')}`)
    .concat(
      env.appUrl.startsWith('https:') ? ['upgrade-insecure-requests'] : []
    )
    .join('; ');
};

// These pages do not need a session.
// The design preview has only sample data, and gives 404 without DESIGN_PREVIEW.
const PUBLIC_PATHS = [
  '/auth',
  '/invitations',
  '/.well-known',
  '/design-preview',
  '/opt-out',
];

const isBelow = (pathname: string, path: string) =>
  pathname === path || pathname.startsWith(`${path}/`);

// Each API route checks the session itself, and answers with JSON.
const needsSession = (pathname: string) =>
  !isBelow(pathname, '/api') &&
  !PUBLIC_PATHS.some((path) => isBelow(pathname, path));

// Asks our own server. The host of the request is not safe for this, because the visitor writes it.
const hasSession = async (req: NextRequest) => {
  const url = `http://127.0.0.1:${process.env.PORT || 3000}/api/auth/session`;
  try {
    const response = await fetch(url, {
      headers: { cookie: req.headers.get('cookie') ?? '' },
    });
    const session = await response.json();
    return Boolean(session?.user);
  } catch {
    return false;
  }
};

export default async function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;

  if (needsSession(pathname) && !(await hasSession(req))) {
    const redirectUrl = new URL('/auth/login', req.url);
    // Only the path, because behind a proxy req.url has the internal address of the server.
    redirectUrl.searchParams.set('callbackUrl', pathname + search);
    return NextResponse.redirect(redirectUrl);
  }

  // These routes can send a form that goes to the identity provider. The policy would stop it.
  if (isBelow(pathname, '/api/oauth')) {
    return NextResponse.next();
  }

  const requestHeaders = new Headers(req.headers);
  const pays = PAY_PATH.test(pathname);
  const csp = generateCSP(pays);

  requestHeaders.set('Content-Security-Policy', csp);

  const response = NextResponse.next({
    request: { headers: requestHeaders },
  });

  if (env.securityHeadersEnabled) {
    // Set security headers
    response.headers.set('Content-Security-Policy', csp);
    Object.entries({
      ...SECURITY_HEADERS,
      ...(pays && PAY_HEADERS),
    }).forEach(([key, value]) => {
      response.headers.set(key, value);
    });
  }

  // All good, let the request through
  return response;
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico|api/auth/session).*)'],
};
