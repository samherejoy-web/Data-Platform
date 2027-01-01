/* Starts the real core service on the test database, for Jest and for the browser tests. */
import { type ChildProcess, spawn, spawnSync } from 'node:child_process';
import path from 'node:path';

const directory = path.resolve(__dirname, '../../../../services/core');
const asyncpg = (name: string) =>
  (process.env[name] as string).replace('postgresql:', 'postgresql+asyncpg:');

/** Real storage. The files have their hash as name, so many runs can use one bucket. */
const storage = () => ({
  PL_S3_ENDPOINT: process.env.PL_TEST_S3_ENDPOINT ?? 'http://127.0.0.1:8333',
  PL_S3_BUCKET: 'prooflead-web-test',
  PL_S3_ACCESS_KEY:
    process.env.PL_TEST_S3_ACCESS_KEY ?? 'local-only-s3-access-key',
  PL_S3_SECRET_KEY:
    process.env.PL_TEST_S3_SECRET_KEY ?? 'local-only-s3-secret-key',
});
const noStorage = {
  PL_S3_ENDPOINT: 'http://127.0.0.1:1',
  PL_S3_BUCKET: 'test',
  PL_S3_ACCESS_KEY: 'test',
  PL_S3_SECRET_KEY: 'test',
};

// The keys for contact values. The import does not work without them.
const keys = {
  PL_DATA_KEYS: `1:${'ab'.repeat(32)}`,
  PL_HASH_KEY: 'cd'.repeat(32),
};
// Each run has its own search indexes.
const SEARCH_URL =
  process.env.PL_TEST_OPENSEARCH_URL ?? 'http://127.0.0.1:9200';
const PREFIX = `web_${Date.now()}_${process.pid}_`;
const workers = new WeakMap<ChildProcess, ChildProcess>();

/**
 * With `full`, the service has storage, the starting fields and a worker. With `search`, it also
 * uses a real OpenSearch.
 */
export const startCore = async (
  port: number,
  publicKey: string,
  { full = false, search = false } = {}
) => {
  const env = {
    ...process.env,
    PL_ENV: 'test',
    PL_DATABASE_URL: asyncpg('TEST_CORE_DATABASE_URL'),
    PL_MIGRATION_DATABASE_URL: asyncpg('TEST_CORE_MIGRATION_DATABASE_URL'),
    PL_REDIS_URL: 'redis://127.0.0.1:1/0',
    PL_TOKEN_PUBLIC_KEY: publicKey,
    // Without an address of the app, the core service has no sign-in for assistants.
    PL_APP_URL: process.env.APP_URL ?? '',
    ...(full ? { ...storage(), ...keys } : noStorage),
    ...(search && {
      PL_OPENSEARCH_URL: SEARCH_URL,
      PL_OPENSEARCH_PREFIX: PREFIX,
    }),
  };
  const run = (...command: string[]) => {
    const { status, stderr } = spawnSync(
      'uv',
      ['run', '--locked', ...command],
      {
        cwd: directory,
        env,
        encoding: 'utf8',
      }
    );
    if (status !== 0) throw new Error(stderr);
  };
  run('alembic', 'upgrade', 'head');
  if (full) run('python', '-m', 'prooflead.fields.seed');
  const core = spawn(
    'uv',
    [
      ...['run', '--locked', 'uvicorn', 'prooflead.app:app_from_env'],
      ...['--factory', '--no-access-log', '--port', `${port}`],
    ],
    { cwd: directory, env, stdio: 'ignore' }
  );
  if (full) {
    workers.set(
      core,
      spawn('uv', ['run', '--locked', 'python', '-m', 'prooflead.worker'], {
        cwd: directory,
        env,
        stdio: 'ignore',
      })
    );
  }
  for (let attempt = 0; attempt < 150; attempt++) {
    const live = await fetch(`http://127.0.0.1:${port}/health/live`).catch(
      () => null
    );
    if (live?.ok) return core;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  await stopCore(core);
  throw new Error('The core service did not start');
};

/** Removes the search indexes of this run. */
export const clearSearch = () =>
  fetch(`${SEARCH_URL}/${PREFIX}*`, { method: 'DELETE' });

export const stopCore = async (core?: ChildProcess) => {
  const worker = core && workers.get(core);
  if (worker) {
    workers.delete(core);
    await stopCore(worker);
  }
  if (!core || core.exitCode !== null) return;
  const stopped = new Promise((resolve) => core.once('exit', resolve));
  core.kill('SIGTERM');
  await stopped;
};
