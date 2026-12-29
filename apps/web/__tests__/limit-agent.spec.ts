import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { limitAgent } from '@/lib/sso/public-url';

let server: http.Server;
let agent: http.Agent;
const get = (path: string) =>
  new Promise<number>((resolve, reject) => {
    const { port } = server.address() as AddressInfo;
    // The SSO library reads an answer in the same way.
    http
      .get({ port, path, agent }, (response) => {
        let size = 0;
        response.on('data', (chunk) => (size += chunk.length));
        response.on('end', () => resolve(size));
      })
      .on('error', reject);
  });

beforeAll(async () => {
  server = http.createServer((req, res) => {
    if (req.url === '/small') return void res.end('a'.repeat(1000));
    if (req.url === '/silent') return;
    const every = req.url === '/slow' ? 50 : 1;
    const part = Buffer.alloc(req.url === '/slow' ? 1 : 64 * 1024, 'a');
    const timer = setInterval(() => res.write(part), every);
    res.on('close', () => clearInterval(timer));
  });
  await new Promise<void>((resolve) => server.listen(0, resolve));
});

beforeEach(() => {
  agent = new http.Agent({ keepAlive: true });
  limitAgent(agent, { bytes: 1024 * 1024, milliseconds: 1500 });
});

afterEach(() => agent.destroy());

afterAll(() => {
  server.closeAllConnections();
  server.close();
});

it('gives a small answer, also many times on one connection', async () => {
  for (let i = 0; i < 5; i++) expect(await get('/small')).toBe(1000);
});

it.each(['/endless', '/slow', '/silent'])(
  'stops the answer %s',
  async (path) => {
    await expect(get(path)).rejects.toThrow('The provider');
  }
);
