import { generateKeyPairSync } from 'node:crypto';
import http from 'node:http';
import { register } from '../../instrumentation';

const good = process.env.PL_TOKEN_PRIVATE_KEY as string;
const rsa = generateKeyPairSync('rsa', { modulusLength: 2048 })
  .privateKey.export({ type: 'pkcs8', format: 'pem' })
  .toString();

const start = async (
  key: string | undefined,
  name = 'PL_TOKEN_PRIVATE_KEY'
) => {
  const saved = process.env[name];
  const exit = jest
    .spyOn(process, 'exit')
    .mockImplementation((() => undefined) as never);
  const log = jest.spyOn(console, 'error').mockImplementation();
  process.env.NEXT_RUNTIME = 'nodejs';
  if (key === undefined) delete process.env[name];
  else process.env[name] = key;
  jest.resetModules();
  await register();
  process.env[name] = saved;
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

it.each([
  ['missing', undefined],
  ['too short', 'ab'.repeat(16)],
])(
  'does not start when the key of the staff secrets is %s',
  async (_n, key) => {
    const { exits, log } = await start(key, 'PL_TOTP_KEY');
    expect(exits).toEqual([[1]]);
    expect(log).toContain('PL_TOTP_KEY');
    if (key) expect(log).not.toContain(key);
  }
);
