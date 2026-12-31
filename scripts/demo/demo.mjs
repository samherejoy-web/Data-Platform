// Fills a local installation with demo accounts and synthetic records.
//
// Usage: node scripts/demo/demo.mjs seed          Makes the accounts and the data. It continues after a stop.
//        node scripts/demo/demo.mjs accounts      Shows the accounts and the password.
//        node scripts/demo/demo.mjs code NAME     Shows the sign-in code of a staff account, for example "superadmin".
//        node scripts/demo/demo.mjs check         Signs in as each account, and examines what it can see.
//
// It uses the same requests as a browser, so it is also a test of the app. Only the signals go
// directly to the service, because no provider of signals is connected.
// The passwords and the codes are in .demo/state.json. Git ignores this folder.
import { execFileSync } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeData, toCsv } from './data.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const STATE = join(ROOT, '.demo', 'state.json');
const env = Object.fromEntries(
  readFileSync(join(ROOT, '.env'), 'utf8').split('\n').filter((line) => /^[A-Z0-9_]+=/.test(line))
    .map((line) => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1)])
);
if (env.PL_ENV !== 'local') {
  console.error('This command is only for a local installation. PL_ENV in .env is not "local".');
  process.exit(1);
}
const WEB = 'http://127.0.0.1:3000';
const MAIL = 'http://127.0.0.1:8025';
const CORE = 'http://127.0.0.1:8000';
const ORIGIN = new URL(env.APP_URL || 'http://localhost:3000').origin;

const STAFF_MAIL = 'prooflead-staff.example';
const STAFF = ['superadmin', 'operations', 'finance', 'support', 'compliance'];
const TEAMS = [
  { key: 'bluepeak', team: 'Bluepeak Growth', plan: 'growth', status: 'approved', credits: 6000, country: 'US', roles: ['owner', 'admin', 'member', 'billing'] },
  { key: 'kaveri', team: 'Kaveri Talent', plan: 'starter', status: 'approved', credits: 1500, country: 'IN', roles: ['owner', 'member'] },
  { key: 'harbor', team: 'Harbor Trial', roles: ['owner'] },
  { key: 'oldtown', team: 'Oldtown Media', plan: 'starter', status: 'suspended', credits: 200, country: 'US', roles: ['owner'] },
];

const state = existsSync(STATE)
  ? JSON.parse(readFileSync(STATE, 'utf8'))
  : { password: `Demo-${randomBytes(9).toString('base64url')}`, accounts: {}, teams: {}, done: {} };
const save = () => {
  mkdirSync(dirname(STATE), { recursive: true, mode: 0o700 });
  writeFileSync(`${STATE}.new`, JSON.stringify(state, null, 2), { mode: 0o600 });
  renameSync(`${STATE}.new`, STATE);
};
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const fail = (message) => { throw new Error(message); };

// Codes of an authenticator app: RFC 6238 with SHA-1, 6 digits and 30 seconds.
const codeOf = (secret, step = Math.floor(Date.now() / 30_000)) => {
  const bits = [...secret].map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0')).join('');
  const key = Buffer.from((bits.match(/.{8}/g) ?? []).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac('sha1', key).update(counter).digest();
  return String((digest.readUInt32BE(digest.at(-1) & 15) & 0x7fffffff) % 1e6).padStart(6, '0');
};

// One browser. `ok` stops the program at each answer that is not good.
class Browser {
  cookies = {};
  team;
  async send(path, { method = 'GET', body, raw, team = this.team } = {}) {
    const headers = { origin: ORIGIN, cookie: Object.entries(this.cookies).map(([k, v]) => `${k}=${v}`).join('; ') };
    if (body) headers['content-type'] = 'application/json';
    if (raw) headers['content-type'] = 'application/octet-stream';
    if (team) headers['x-account-id'] = team;
    const answer = await fetch(WEB + path, { method, headers, redirect: 'manual', body: raw ?? (body && JSON.stringify(body)) });
    for (const line of answer.headers.getSetCookie()) {
      const [pair] = line.split(';');
      this.cookies[pair.slice(0, pair.indexOf('='))] = pair.slice(pair.indexOf('=') + 1);
    }
    const text = await answer.text();
    let json;
    try { json = JSON.parse(text); } catch { /* A page or a file. */ }
    return { status: answer.status, text, json };
  }
  async ok(path, options = {}) {
    const answer = await this.send(path, options);
    if (answer.status >= 300) fail(`${options.method ?? 'GET'} ${path}: ${answer.status} ${answer.text.slice(0, 400)}`);
    return answer.json;
  }
  core(path, options) { return this.ok(`/api/core/v1${path}`, options); }
  post(path, body, more) { return this.core(path, { method: 'POST', body, ...more }); }
  put(path, body, more) { return this.core(path, { method: 'PUT', body, ...more }); }
}

const until = async (read, ready, name, seconds = 120) => {
  let last;
  for (const end = Date.now() + seconds * 1000; Date.now() < end; await sleep(700)) {
    last = await read();
    if (ready(last)) return last;
  }
  return fail(`${name} did not finish: ${JSON.stringify(last).slice(0, 300)}`);
};

const mailTo = async (email, part) => {
  const found = await until(
    async () => {
      const list = await (await fetch(`${MAIL}/api/v1/search?query=${encodeURIComponent(`to:"${email}"`)}`)).json();
      for (const { ID } of list.messages ?? []) {
        const { HTML } = await (await fetch(`${MAIL}/api/v1/message/${ID}`)).json();
        const link = [...HTML.matchAll(/href="([^"]*)"/g)].map(([, one]) => one.replaceAll('&amp;', '&')).find((one) => one.includes(part));
        if (link) return link;
      }
      return null;
    }, Boolean, `The mail to ${email}`, 20);
  return new URL(found);
};

const signIn = async (name) => {
  const account = state.accounts[name] ?? fail(`There is no account ${name}`);
  const browser = new Browser();
  await browser.ok('/api/auth/login', { method: 'POST', body: { email: account.email, password: state.password } });
  browser.team = account.team && state.teams[account.team]?.id;
  if (account.secret) {
    // A code works one time, so a second sign-in in the same 30 seconds needs the next one.
    for (let turn = 0; ; turn++) {
      const answer = await browser.send('/api/staff/second-factor/check', { method: 'POST', body: { code: codeOf(account.secret, Math.floor(Date.now() / 30_000) + (turn ? 1 : 0)) } });
      if (answer.status === 200) break;
      if (turn > 1) fail(`The code of ${name} does not work: ${answer.text}`);
      if (turn) await sleep(30_000);
    }
    browser.team = undefined;
  }
  return browser;
};

const once = async (name, work) => {
  if (state.done[name]) return;
  process.stdout.write(`${name} ... `);
  await work();
  state.done[name] = true;
  save();
  console.log('done');
};

const signUp = async (name, email, person, team) => {
  const browser = new Browser();
  await browser.ok('/api/auth/join', { method: 'POST', body: { name: person, email, password: state.password, team } });
  const link = await mailTo(email, 'token=');
  await browser.ok('/api/auth/confirm-email', { method: 'POST', body: { token: link.searchParams.get('token') } });
  state.accounts[name] = { email };
};

const invite = async (owner, slug, name, email, person, role) => {
  await owner.ok(`/api/teams/${slug}/invitations`, { method: 'POST', body: { email, role, sentViaEmail: true } });
  const inviteToken = (await mailTo(email, '/invitations/')).pathname.split('/').pop();
  const browser = new Browser();
  await browser.ok('/api/auth/join', { method: 'POST', body: { name: person, email, password: state.password, inviteToken } });
  await browser.ok('/api/auth/login', { method: 'POST', body: { email, password: state.password } });
  await browser.ok(`/api/teams/${slug}/invitations`, { method: 'PUT', body: { inviteToken } });
  state.accounts[name] = { email };
};

const title = (text) => text[0].toUpperCase() + text.slice(1);
const makeAccounts = async () => {
  for (const [key, team, domain, roles] of [
    ['', 'ProofLead Staff', STAFF_MAIL, STAFF],
    ...TEAMS.map((one) => [`${one.key}-`, one.team, `${one.key}.example`, one.roles]),
  ]) {
    const [first, ...others] = roles;
    const group = key ? key.slice(0, -1) : 'staff';
    await once(`account ${key}${first}`, async () => {
      await signUp(`${key}${first}`, `${first}@${domain}`, `${title(group)} ${title(first)}`, team);
      const [{ id, slug }] = (await (await signIn(`${key}${first}`)).ok('/api/teams')).data;
      state.teams[group] = { id, slug, name: team };
      state.accounts[`${key}${first}`].team = group;
    });
    let owner;
    for (const role of others)
      await once(`account ${key}${role}`, async () => {
        owner ??= await signIn(`${key}${first}`);
        await invite(owner, state.teams[group].slug, `${key}${role}`, `${role}@${domain}`, `${title(group)} ${title(role)}`, key ? role.toUpperCase() : 'MEMBER');
        state.accounts[`${key}${role}`].team = group;
      });
  }
  for (const role of STAFF)
    await once(`staff role ${role}`, async () => {
      const { email } = state.accounts[role];
      execFileSync('docker', ['compose', 'exec', '-T', '-e', 'STAFF_NAME=demo', 'web', 'node', 'scripts/staff-grant.mts', email, role], { cwd: ROOT, stdio: ['ignore', 'ignore', 'inherit'] });
      const browser = await signIn(role);
      const { data: { secret } } = await browser.ok('/api/staff/second-factor/start', { method: 'POST', body: { password: state.password } });
      const { data: { recoveryCodes } } = await browser.ok('/api/staff/second-factor/confirm', { method: 'POST', body: { code: codeOf(secret) } });
      Object.assign(state.accounts[role], { secret, recoveryCodes });
    });
};

// Uploads a file, and gives the batch after the worker read it.
const upload = async (staff, filename, text, more) => {
  const data = Buffer.from(text);
  const made = await staff.post('/admin/imports', { filename, size_bytes: data.length, ...more });
  for (let number = 1, start = 0; start < data.length; number++, start += made.part_bytes)
    await staff.core(`/admin/imports/${made.id}/parts/${number}`, { method: 'PUT', raw: data.subarray(start, start + made.part_bytes) });
  await staff.post(`/admin/imports/${made.id}/complete`);
  return waitFor(staff, made.id, 'mapping');
};
const waitFor = (staff, id, status) =>
  until(() => staff.core(`/admin/imports/${id}`), (one) => one.status === status || (one.status === 'failed' && fail(`Import failed: ${one.error_code}`)), `The import (${status})`, 240);

const load = async (staff, filename, rows, more) => {
  const keys = Object.keys(rows.reduce((all, row) => ({ ...all, ...row }), {}));
  // The header of a column is a word that people use. The file is then as a real one.
  let batch = await upload(staff, filename, toCsv(rows, keys, keys.map((key) => title(key.replaceAll('_', ' ')))), more);
  batch = await staff.put(`/admin/imports/${batch.id}/mapping`, { version: batch.version, mapping: keys.map((key, position) => ({ position, action: 'map', key })) });
  if (Object.keys(batch.problems).length) fail(`Mapping: ${JSON.stringify(batch.problems)}`);
  await staff.post(`/admin/imports/${batch.id}/dry-run`, { version: batch.version });
  batch = await waitFor(staff, batch.id, 'ready');
  await staff.post(`/admin/imports/${batch.id}/start`, { version: batch.version });
  batch = await waitFor(staff, batch.id, 'done');
  console.log(JSON.stringify(batch.counts));
  return batch;
};

const makeRecords = async (data) => {
  let staff;
  const step = (name, work) => once(name, async () => work((staff ??= await signIn('operations'))));
  const day = new Date().toISOString().slice(0, 10);
  await step('import companies', (one) => load(one, 'demo-companies.csv', data.companies, { source_name: 'Demo company register', source_class: 'public_business_source', source_date: day }));
  await step('import people in India', (one) => load(one, 'demo-people-india.csv', data.india, { source_name: 'Demo partner India', source_class: 'licensed_partner', source_date: day }));
  await step('import people in other countries', (one) => load(one, 'demo-people-global.csv', data.rest, { source_name: 'Demo partner global', source_class: 'licensed_partner', source_date: day }));
  await step('import with duplicates and bad rows', (one) => load(one, 'demo-trade-show.csv', data.event, { source_name: 'Demo trade show', source_class: 'manual_research', source_date: day }));
  await step('import and undo', async (one) => {
    const batch = await load(one, 'demo-wrong-file.csv', data.wrong, { source_name: 'Demo wrong file' });
    await one.post(`/admin/imports/${batch.id}/undo`, { version: batch.version, reason: 'This was the wrong file' });
    await waitFor(one, batch.id, 'undone');
  });
  await step('import that waits for a mapping', async (one) => {
    const rows = data.india.slice(0, 30).map((p) => [`${p.first_name} ${p.last_name}`, p.title, p.company_name, p.primary_email, p.work_phone, p.city, p.country]);
    const names = ['Name', 'Designation', 'Company', 'Email ID', 'Phone', 'City', 'Country'];
    await upload(one, 'demo-try-the-mapping.csv', toCsv(rows, Object.keys(names), names), { source_name: 'Demo mapping exercise' });
  });
  await once('signals', async () => {
    // The worker has the rights and the keys. It reads the signals from its standard input.
    const program = [
      'import asyncio, json, os',
      'from sqlalchemy import text',
      'from prooflead.config import Settings',
      'from prooflead.db import Database',
      'from prooflead.imports.load import rebuild_companies',
      'from prooflead.jobs import WORKER',
      'from prooflead.signals.models import Signal',
      'from prooflead.signals.service import save',
      'async def main():',
      '    settings = Settings(); database = Database(settings.database_url)',
      '    signals = [Signal(**one) for one in json.loads(os.fdopen(0).read())]',
      '    async with database.session(WORKER) as session:',
      '        await session.execute(text("INSERT INTO core.signal_sources (key, enabled, last_run_at) VALUES (\'demo\', false, now()) ON CONFLICT DO NOTHING"))',
      '        changed = await save(session, "demo", signals)',
      '        await rebuild_companies(session, settings.cipher(), changed)',
      '    print(len(changed), "companies with signals")',
      '    await database.dispose()',
      'asyncio.run(main())',
    ].join('\n');
    process.stdout.write(execFileSync('docker', ['compose', 'exec', '-T', 'worker', '/app/.venv/bin/python', '-c', program], { cwd: ROOT, input: JSON.stringify(data.signals), stdio: ['pipe', 'pipe', 'inherit'] }));
  });
};

const rule = (field, ...values) => ({ field, op: 'is', values });
const find = (browser, entity, filters, size = 25) =>
  browser.post(`/search/${entity}`, { filters: { all: filters }, columns: entity === 'person' ? ['full_name', 'title', 'company_name'] : ['company_name'], size });

const makeSettings = async () => {
  await once('plans and account states', async () => {
    const boss = await signIn('superadmin');
    for (const { key, team, plan, status } of TEAMS.filter((one) => one.plan))
      await boss.core(`/admin/accounts/${state.teams[key].id}`, { method: 'PATCH', body: { plan, status: status === 'suspended' ? 'approved' : status, reason: `Demo plan of ${team}` } });
  });
  await once('billing countries', async () => {
    for (const { key, country } of TEAMS.filter((one) => one.country))
      await (await signIn(`${key}-owner`)).put('/billing-country', { country });
  });
  await once('credits', async () => {
    const finance = await signIn('finance');
    for (const { key, credits } of TEAMS.filter((one) => one.credits))
      await finance.post(`/admin/accounts/${state.teams[key].id}/credits`, { credits, reason: 'Demo credits', key: `demo-${key}` });
    // More than 10,000 credits in one day. A superadmin must approve it.
    await finance.post(`/admin/accounts/${state.teams.bluepeak.id}/credits`, { credits: 25_000, reason: 'Demo of a large change that needs an approval', key: 'demo-large' });
  });
  await once('suppression list', async () => {
    const staff = await signIn('compliance');
    const { india } = makeData();
    await staff.post('/admin/suppression', { keys: india.slice(100, 112).map((one) => ({ kind: 'email', value: one.primary_email })), source: 'opt_out', reason: 'Demo opt-out requests' });
    await staff.post('/admin/suppression', { keys: india.slice(120, 123).map((one) => ({ kind: 'linkedin', value: one.person_linkedin_url })), source: 'legal', reason: 'Demo legal request' });
  });
  await once('suspended account', async () => {
    const boss = await signIn('superadmin');
    await boss.core(`/admin/accounts/${state.teams.oldtown.id}`, { method: 'PATCH', body: { status: 'suspended', reason: 'Demo of a suspended account' } });
  });
};

const order = async (browser, { format = 'csv', ...body }) => {
  const { max_credits } = await browser.post('/exports/price', body);
  const { id } = await browser.post('/exports', { ...body, format, key: `demo-${randomBytes(6).toString('hex')}`, max_credits });
  const done = await until(() => browser.core(`/exports/${id}`), (one) => ['complete', 'stopped', 'cancelled'].includes(one.status), 'The export', 180);
  console.log(`${done.status}: ${done.delivered} of ${done.total} records, ${done.charged} credits`);
  if (done.status !== 'complete' || !done.delivered) fail(`Export: ${JSON.stringify(done)}`);
};

const makeWork = async () => {
  await once('search index is ready', async () => {
    const browser = await signIn('bluepeak-owner');
    let last = -1;
    await until(async () => {
      const answer = await browser.send('/api/core/v1/search/person/total', { method: 'POST', body: { filters: {} } });
      const now = answer.json?.total ?? 0;
      const same = now > 2500 && now === last;
      last = now;
      if (!same) await sleep(2000);
      return same;
    }, Boolean, 'The copy to the search', 240);
    console.log(`${last} people`);
  });
  await once('saved views', async () => {
    const owner = await signIn('bluepeak-owner');
    await owner.post('/views', { name: 'Leaders in Bengaluru', filters: { all: [rule('city', 'Bengaluru'), rule('management_level', 'Executive', 'Senior management')] }, columns: ['full_name', 'title', 'company_name', 'city', 'primary_email'] });
    await owner.post('/views', { name: 'US software buyers', filters: { all: [rule('country', 'United States'), rule('industry', 'Software')] }, columns: ['full_name', 'title', 'company_name', 'industry', 'employee_range'] });
    await (await signIn('kaveri-owner')).post('/views', { name: 'HR contacts', filters: { all: [{ field: 'title', op: 'contains', values: ['HR', 'Human Resources', 'Recruiter'] }] }, columns: ['full_name', 'title', 'company_name', 'mobile_phone'] });
  });
  await once('limits of members', async () => {
    const owner = await signIn('bluepeak-owner');
    const { data } = await owner.ok(`/api/teams/${state.teams.bluepeak.slug}/members`);
    const member = data.find((one) => one.user.email === state.accounts['bluepeak-member'].email);
    await owner.put(`/credits/limits/${member.userId}`, { credits: 500 });
  });
  await once('reveals', async () => {
    const member = await signIn('bluepeak-member');
    const { rows } = await find(member, 'person', [rule('country', 'India'), rule('primary_email_status', 'Deliverable')]);
    const answer = await member.post('/reveal', { entity: 'person', ids: rows.map((row) => row.id), fields: ['primary_email', 'mobile_phone'], key: 'demo-reveal-1' });
    state.revealed = answer.rows.map((row) => row.contacts.primary_email?.value).filter(Boolean);
    if (state.revealed.length < 10) fail('The reveal gave too few emails.');
    const other = await signIn('kaveri-member');
    const found = await find(other, 'person', [rule('city', 'Pune'), rule('primary_email_status', 'Deliverable')]);
    await other.post('/reveal', { entity: 'person', ids: found.rows.map((row) => row.id), fields: ['primary_email'], key: 'demo-reveal-2' });
  });
  // An account gets a record again for free, so each export has its own step.
  const columns = ['full_name', 'title', 'company_name', 'country', 'primary_email', 'primary_email_status'];
  await once('export of people as CSV', async () =>
    order(await signIn('bluepeak-owner'), { entity: 'person', filters: { all: [rule('country', 'United States')] }, count: 200, columns }));
  await once('export of companies as Excel', async () =>
    order(await signIn('bluepeak-member'), { entity: 'company', filters: { all: [rule('company_country', 'India')] }, count: 60, columns: ['company_name', 'industry', 'employee_count', 'company_city', 'website'], format: 'xlsx' }));
  await once('export of people as JSON', async () =>
    order(await signIn('kaveri-owner'), { entity: 'person', filters: { all: [rule('city', 'Chennai')] }, count: 80, columns, format: 'json' }));
  await once('own suppression list', async () => {
    const admin = await signIn('bluepeak-admin');
    await admin.post('/suppression', { keys: [{ kind: 'domain', value: 'existing-customer.example' }, { kind: 'email', value: 'partner@existing-customer.example' }] });
  });
  await once('bounce report', async () => {
    const member = await signIn('bluepeak-member');
    const rows = state.revealed.slice(0, 5).map((email, i) => ({ email, code: i < 4 ? '5.1.1' : '4.2.2' }));
    const { id } = await member.core('/bounces?type=csv', { method: 'POST', raw: Buffer.from(toCsv(rows)) });
    await until(() => member.core(`/bounces/${id}`), (one) => one.status !== 'processing', 'The bounce report');
  });
  await once('list audit', async () => {
    const owner = await signIn('bluepeak-owner');
    const { india, rest } = makeData();
    const rows = [...india.slice(200, 290), ...rest.slice(200, 260)].map((one, i) => ({ 'First name': one.first_name, 'Last name': one.last_name, Email: i % 12 ? one.primary_email : i % 24 ? 'not an address' : '', Company: one.company_name, 'Company domain': one.domain, 'Job title': one.title, 'Person country': one.country, Mobile: one.mobile_phone }));
    const { id } = await owner.core('/list-audits?name=demo-old-crm-list.csv', { method: 'POST', raw: Buffer.from(toCsv(rows)) });
    const ready = await until(() => owner.core(`/list-audits/${id}`), (one) => one.status === 'mapping' || (one.status === 'failed' && fail(one.message)), 'The list audit');
    await owner.post(`/list-audits/${id}/start`, { columns: ready.columns.filter((one) => one.suggested).map(({ position, suggested }) => ({ position, key: suggested })), country: 'India' });
    await until(() => owner.core(`/list-audits/${id}`), (one) => one.status === 'done' || (one.status === 'failed' && fail(one.message)), 'The report of the list audit', 240);
  });
  await once('API key', async () => {
    const owner = await signIn('bluepeak-owner');
    const { token } = await owner.post('/api-keys', { name: 'Demo CRM connection', scopes: ['search', 'reveal'], daily_credits: 100 });
    state.apiKey = token;
    for (const city of ['Austin', 'Hyderabad']) {
      const answer = await fetch(`${CORE}/api/v1/search`, { method: 'POST', headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' }, body: JSON.stringify({ filters: { all: [rule('city', city)] }, columns: ['full_name', 'title'] }) });
      if (answer.status !== 200) fail(`Public API: ${answer.status} ${await answer.text()}`);
    }
  });
};

const show = () => {
  console.log(`\nAddress:  ${ORIGIN}\nMail:     ${MAIL} (port 8025)\nPassword: ${state.password}  (for all accounts)\n`);
  for (const [name, { email, team, secret }] of Object.entries(state.accounts))
    console.log(`${name.padEnd(18)} ${email.padEnd(38)} ${secret ? 'staff, needs a code' : state.teams[team]?.name ?? ''}`);
  console.log('\nCode of a staff account: node scripts/demo/demo.mjs code superadmin');
};

const check = async () => {
  let bad = 0;
  const is = (name, good, more = '') => { console.log(good ? 'PASS' : 'FAIL', name, good ? '' : more); if (!good) bad++; };
  const status = async (browser, path, options) => (await browser.send(path, options)).status;
  // Each staff role, and the pages that it must and must not open.
  const pages = {
    superadmin: { open: ['', '/customers', '/imports', '/companies', '/fields', '/rates', '/plans', '/brand', '/gates', '/suppression', '/jobs', '/audit'], closed: [] },
    operations: { open: ['', '/imports', '/companies'], closed: ['/plans', '/brand'] },
    finance: { open: ['', '/customers', '/plans'], closed: ['/imports', '/brand'] },
    support: { open: ['', '/customers', '/suppression'], closed: ['/imports', '/plans'] },
    compliance: { open: ['/suppression', '/gates'], closed: ['/imports', '/plans'] },
  };
  for (const [role, { open, closed }] of Object.entries(pages)) {
    const browser = await signIn(role);
    for (const page of open) is(`${role} opens /admin${page}`, (await status(browser, `/admin${page}`)) === 200, await status(browser, `/admin${page}`));
    for (const page of closed) is(`${role} cannot open /admin${page}`, (await status(browser, `/admin${page}`)) === 404, await status(browser, `/admin${page}`));
    if (role === 'superadmin') {
      const { customers, system } = await browser.core('/admin/overview');
      is('the overview has numbers', customers.credits_used > 0 && customers.exports_complete >= 3 && system.jobs_failed === 0, JSON.stringify({ customers, system }));
      is('a credit change waits for an approval', state.approved || (await browser.core('/admin/credit-changes?waiting=true')).rows.length > 0);
    }
    if (role === 'finance') is('a bounce report waits for a decision', (await browser.core('/admin/bounces')).length > 0);
  }
  for (const { key, roles, status: kind } of TEAMS)
    for (const role of roles) {
      const browser = await signIn(`${key}-${role}`);
      const { slug } = state.teams[key];
      for (const page of ['search', 'exports']) is(`${key}-${role} opens ${page}`, (await status(browser, `/teams/${slug}/${page}`)) === 200, await status(browser, `/teams/${slug}/${page}`));
      is(`${key}-${role} cannot open /admin`, (await status(browser, '/admin')) === 404);
      const people = await browser.send('/api/core/v1/search/person', { method: 'POST', body: { filters: {}, columns: ['full_name', 'primary_email'] } });
      if (kind === 'suspended') is(`${key}-${role} cannot reveal`, (await status(browser, '/api/core/v1/reveal', { method: 'POST', body: { entity: 'person', ids: [crypto.randomUUID()], fields: ['primary_email'], key: `check-${Date.now()}` } })) === 403);
      else is(`${key}-${role} finds people, and the emails are hidden`, people.json?.total > 2000 && !/\w{2,}@/.test(people.text), `${people.status} ${people.text.slice(0, 200)}`);
      const other = key === 'kaveri' ? 'bluepeak' : 'kaveri';
      is(`${key}-${role} cannot use ${other}`, (await status(browser, '/api/core/v1/credits', { team: state.teams[other].id })) === 403);
    }
  const owner = await signIn('bluepeak-owner');
  const total = async (entity, ...rules) => (await owner.post(`/search/${entity}/total`, { filters: { all: rules } })).total;
  is('global centres', (await total('company', rule('global_centre', 'in_house'))) > 10);
  is('signals', (await total('company', rule('signal_types', 'hiring'))) > 50);
  is('closed markets stay hidden', (await total('person', rule('country', 'Germany'))) === 0);
  const { rows: [top] } = await find(owner, 'company', [rule('company_relation_type', 'gcc_unit')]);
  is('company tree', (await owner.core(`/companies/${top.id}/tree`)).above.length === 1);
  console.log(bad ? `${bad} checks failed` : 'All checks passed');
  process.exitCode = bad ? 1 : 0;
};

const [command, name] = process.argv.slice(2);
if (command === 'seed') {
  await makeAccounts();
  await makeRecords(makeData());
  await makeSettings();
  await makeWork();
  show();
} else if (command === 'accounts') show();
else if (command === 'code') {
  const { secret } = state.accounts[name] ?? fail(`There is no account ${name}`);
  if (!secret) fail('This account needs no code.');
  console.log(`${codeOf(secret)}  (${30 - (Math.floor(Date.now() / 1000) % 30)} seconds)`);
} else if (command === 'check') await check();
else {
  console.error('Give a command: seed, accounts, code or check');
  process.exitCode = 1;
}
