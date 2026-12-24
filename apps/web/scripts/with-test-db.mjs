// Makes a new database and a new role, runs a command with them, then drops both.
// Usage: node scripts/with-test-db.mjs COMMAND [ARGUMENTS]
// The three PL_TEST_* URLs are the same as in the tests of the core service.
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import pg from 'pg';

const url = (name, database) => {
  const value = process.env[name];
  if (!value) throw new Error(`Set ${name}`);
  const result = new URL(value.replace('+asyncpg', ''));
  if (database) result.pathname = `/${database}`;
  return result;
};

const run = async (connection, ...statements) => {
  const client = new pg.Client({ connectionString: connection.href });
  await client.connect();
  try {
    for (const statement of statements) await client.query(statement);
  } finally {
    await client.end();
  }
};

const [command, ...args] = process.argv.slice(2);
const name = `prooflead_web_test_${randomBytes(6).toString('hex')}`;
const password = randomBytes(16).toString('hex');
const admin = url('PL_TEST_SUPERUSER_DATABASE_URL');
const web = url('PL_TEST_SUPERUSER_DATABASE_URL', name);
web.username = name;
web.password = password;

let child;
// Without this, Ctrl-C stops this process before it drops the database.
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => child?.kill(signal));
}

let status = 1;
try {
  await run(
    admin,
    `CREATE DATABASE ${name}`,
    `CREATE ROLE ${name} LOGIN PASSWORD '${password}'`,
    `GRANT CREATE ON DATABASE ${name} TO pl_owner`
  );
  // The same rights as in db/role.sh.
  await run(
    url('PL_TEST_SUPERUSER_DATABASE_URL', name),
    `GRANT USAGE, CREATE ON SCHEMA public TO ${name}`
  );
  const env = {
    ...process.env,
    DATABASE_URL: web.href,
    TEST_CORE_DATABASE_URL: url('PL_TEST_DATABASE_URL', name).href,
    TEST_CORE_MIGRATION_DATABASE_URL: url(
      'PL_TEST_MIGRATION_DATABASE_URL',
      name
    ).href,
  };
  // The command does not need the superuser.
  delete env.PL_TEST_SUPERUSER_DATABASE_URL;
  const migrated = spawnSync('npx', ['prisma', 'migrate', 'deploy'], {
    env,
    stdio: ['ignore', 'ignore', 'inherit'],
  });
  if (migrated.status !== 0) throw new Error('The migration failed');
  child = spawn(command, args, { env, stdio: 'inherit' });
  status = await new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('exit', (code) => resolve(code ?? 1));
  });
} finally {
  await run(
    admin,
    `DROP DATABASE IF EXISTS ${name} WITH (FORCE)`,
    `DROP ROLE IF EXISTS ${name}`
  );
}
process.exit(status);
