import http from 'node:http';
import { PREFIX, corePath, sendBadPath } from './path';

// Next.js changes ".." and "//" before it calls a route, so the route cannot refuse them.
// This guard sees each request before Next.js does.
export const installPathGuard = () => {
  const emit = http.Server.prototype.emit;
  http.Server.prototype.emit = function (event: string, ...args: any[]) {
    if (event === 'request') {
      const [req, res] = args;
      if (req.url.startsWith(`${PREFIX}/`) && corePath(req.url) === null) {
        sendBadPath(res);
        return true;
      }
    }
    return emit.apply(this, [event, ...args] as any);
  };
};
