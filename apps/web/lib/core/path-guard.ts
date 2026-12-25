import http from 'node:http';
import { PREFIX, RAW_URL, corePath, sendBadPath } from './path';

// Next.js can load this module two times. The mark is on the function, so both copies see it.
const INSTALLED = Symbol.for('prooflead.pathGuard');

// Next.js changes ".." and "//" before it calls a route, so the route cannot refuse them. It also
// removes the query value "path", because this is the name of the route part.
// This guard sees each request before Next.js does. It keeps the raw URL for the route.
export const installPathGuard = () => {
  const emit = http.Server.prototype.emit as any;
  if (emit[INSTALLED]) return;
  const guarded = function (this: http.Server, event: string, ...args: any[]) {
    if (event === 'request') {
      const [req, res] = args;
      if (req.url.startsWith(`${PREFIX}/`)) {
        if (corePath(req.url) === null) {
          sendBadPath(res);
          return true;
        }
        req[RAW_URL] = req.url;
      }
    }
    return emit.apply(this, [event, ...args]);
  };
  http.Server.prototype.emit = Object.assign(guarded, { [INSTALLED]: true });
};
