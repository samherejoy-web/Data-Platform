import dns from 'node:dns';
import type http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import type { LookupFunction } from 'node:net';
import ipaddr from 'ipaddr.js';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';

const TIMEOUT_MS = 8000;
const MAX_BYTES = 1024 * 1024;

const badUrl = (message = 'Use an https address that is public.') =>
  new ApiError(422, message, 'bad_url');

// False for private, loopback, link-local and all other special addresses.
const isPublic = (address: string) =>
  ipaddr.isValid(address) && ipaddr.process(address).range() === 'unicast';

// The connection uses the addresses of this answer. So the name cannot point to a public address
// for the check and to a private address for the connection.
const publicLookup: LookupFunction = (hostname, options, callback) => {
  dns.lookup(hostname, { ...options, all: true }, (error, addresses) => {
    if (error) {
      callback(error, '', 0);
    } else if (
      !addresses.length ||
      !addresses.every(({ address }) => isPublic(address))
    ) {
      callback(badUrl(), '', 0);
    } else if (options.all) {
      callback(null, addresses);
    } else {
      callback(null, addresses[0].address, addresses[0].family);
    }
  });
};

const parse = (value: string) => {
  const url = URL.canParse(value) ? new URL(value) : null;
  const host = url?.hostname.replace(/^\[|\]$/g, '') ?? '';
  // Node.js does not look up an IP address, so this checks it.
  if (url?.protocol !== 'https:' || (net.isIP(host) && !isPublic(host))) {
    throw badUrl();
  }
  return { url, host };
};

export const checkPublicUrl = async (value: string) => {
  const { host } = parse(value);
  await new Promise<void>((resolve, reject) =>
    publicLookup(host, {}, (error) => (error ? reject(badUrl()) : resolve()))
  );
};

// Reads a text from a URL that a customer typed. It does not follow redirects.
export const fetchPublic = (value: string) =>
  new Promise<string>((resolve, reject) => {
    const fail = (error?: unknown) =>
      reject(
        error instanceof ApiError
          ? error
          : badUrl('We could not read this address.')
      );
    const request = https.get(
      parse(value).url,
      {
        agent: false,
        lookup: publicLookup,
        signal: AbortSignal.timeout(TIMEOUT_MS),
      },
      (response) => {
        const chunks: Buffer[] = [];
        let size = 0;
        response.on('error', fail);
        response.on('data', (chunk: Buffer) => {
          size += chunk.length;
          if (size > MAX_BYTES)
            request.destroy(badUrl('This file is too large.'));
          chunks.push(chunk);
        });
        response.on('end', () =>
          response.statusCode === 200
            ? resolve(Buffer.concat(chunks).toString('utf8'))
            : fail()
        );
      }
    );
    request.on('error', fail);
  });

// Stops each request of this agent that takes too long or gets too many bytes. The SSO library has
// no limits, so a provider can else fill the memory with one answer that has no end.
export const limitAgent = (
  agent: http.Agent,
  { bytes = MAX_BYTES, milliseconds = TIMEOUT_MS } = {},
  isFree: (host?: string | null) => boolean = () => false
) => {
  // Node.js calls this method for each request, but the types do not have it.
  const target = agent as unknown as {
    addRequest: (req: http.ClientRequest, options: http.RequestOptions) => void;
  };
  const addRequest = target.addRequest.bind(agent);
  target.addRequest = (req, options) => {
    addRequest(req, options);
    if (isFree(options.host)) return;
    const start = Date.now();
    let before: number | undefined;
    const timer = setInterval(() => {
      // A connection can have more than one request, so this counts from the start of this one.
      const read = req.socket?.bytesRead ?? 0;
      before ??= req.reusedSocket ? read : 0;
      const isLate = Date.now() - start > milliseconds;
      if (!isLate && read - before <= bytes) return;
      clearInterval(timer);
      const error = new Error(
        isLate ? 'The provider is too slow.' : 'The provider sends too much.'
      );
      const { res } = req as unknown as { res?: http.IncomingMessage };
      req.destroy(error);
      // After the start of the answer, Node.js gives this error to the answer only.
      if (res && req.listenerCount('error')) req.emit('error', error);
    }, 50);
    timer.unref();
    req.once('close', () => clearInterval(timer));
  };
};

// The SSO library calls an OIDC provider with the default agent of Node.js, at each sign-in.
// This makes the same check for those connections. NextAuth calls our own address in that way.
export const protectDefaultAgent = () => {
  const ownHost = new URL(env.appUrl).hostname;
  const { options } = https.globalAgent as unknown as {
    options: { lookup?: LookupFunction };
  };
  options.lookup = (hostname, settings, callback) =>
    hostname === ownHost
      ? dns.lookup(hostname, settings, callback)
      : publicLookup(hostname, settings, callback);
  limitAgent(https.globalAgent, {}, (host) => host === ownHost);
};
