import { generateKeyPairSync } from 'node:crypto';
import http from 'node:http';
import { register } from '../../instrumentation';

const good = process.env.PL_TOKEN_PRIVATE_KEY as string;
const rsa = generateKeyPairSync('rsa', { modulusLength: 2048 })
  .privateKey.export({ type: 'pkcs8', format: 'pem' })
  .toString();

const start = async (key: string | undefined) => {
  const exit = jest
    .spyOn(process, 'exit')
    .mockImplementation((() => undefined) as never);
  const log = jest.spyOn(console, 'error').mockImplementation();
  process.env.NEXT_RUNTIME = 'nodejs';
  if (key === undefined) delete process.env.PL_TOKEN_PRIVATE_KEY;
  else process.env.PL_TOKEN_PRIVATE_KEY = key;
  jest.resetModules();
  await register();
  const result = {
    exits: exit.mock.calls,
    log: JSON.stringify(log.mock.calls),
  };
  exit.mockRestore();
  log.mockRestore();
  return result;
};

// register() changes this function for the process, and Jest runs other files in the same process.
const { emit } = http.Server.prototype;
afterEach(() => {
  http.Server.prototype.emit = emit;
});

it.each([
  ['missing', undefined],
  ['empty', ''],
  ['not a key', 'some-secret-text'],
  ['a different type', rsa],
])('does not start when the signing key is %s', async (_name, key) => {
  const { exits, log } = await start(key);
  expect(exits).toEqual([[1]]);
  expect(log).toContain('PL_TOKEN_PRIVATE_KEY');
  if (key) expect(log).not.toContain(key.slice(0, 20));
});

it('starts with a good key', async () => {
  expect((await start(good)).exits).toEqual([]);
});
