import type { IncomingMessage } from 'node:http';
import ipaddr from 'ipaddr.js';
import env from './env';

const isTrusted = (address: ipaddr.IPv4 | ipaddr.IPv6) =>
  env.trustedProxies.some((item) => {
    const [network, bits] = item.includes('/')
      ? ipaddr.parseCIDR(item)
      : [ipaddr.process(item), undefined];
    return (
      network.kind() === address.kind() &&
      address.match(network, bits ?? (network.kind() === 'ipv4' ? 32 : 128))
    );
  });

// One person can use all addresses of an IPv6 /64 network, so that network counts as one address.
const toText = (address: ipaddr.IPv4 | ipaddr.IPv6) =>
  address.kind() === 'ipv4'
    ? address.toString()
    : (address as ipaddr.IPv6).parts.slice(0, 4).join(':');

// The address of the visitor. A visitor can write any text in X-Forwarded-For. So this reads the
// header only behind a proxy in TRUSTED_PROXIES, from the end, up to the first unknown address.
export const clientAddress = (req: IncomingMessage) => {
  const socket = req.socket?.remoteAddress ?? '';
  if (!ipaddr.isValid(socket)) return 'unknown';
  let address = ipaddr.process(socket);
  const hops = String(req.headers['x-forwarded-for'] ?? '').split(',');
  while (hops.length && isTrusted(address)) {
    const hop = hops.pop()!.trim();
    if (!ipaddr.isValid(hop)) break;
    address = ipaddr.process(hop);
  }
  return toText(address);
};
