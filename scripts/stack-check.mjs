// Usage: node stack-check.mjs [WEB_URL] [MAIL_URL]. Signs up, confirms, signs in and calls the core service.
// With STAFF_COMMAND, it also gives the new person a staff role, and imports, finds and undoes a file.
import { execSync } from 'node:child_process';
import { createHash, createHmac, randomBytes } from 'node:crypto';
const web = process.argv[2] ?? 'http://localhost:3000';
const mail = process.argv[3] ?? 'http://127.0.0.1:18025';
let failed = 0;
const check = (name, ok, more = '') => { console.log(ok ? 'PASS' : 'FAIL', name, ok ? '' : more); if (!ok) failed++; };
const id = Date.now().toString(36);
const email = `check-${id}@company.example`, password = `a-long-password-${id}`;
let cookie = '';
const call = async (path, { method = 'GET', body, headers = {} } = {}) => {
  const r = await fetch(web + path, { method, redirect: 'manual', body: body && JSON.stringify(body),
    headers: { ...(body && { 'content-type': 'application/json' }), origin: web, cookie, ...headers } });
  const text = await r.text(); let json; try { json = JSON.parse(text); } catch {}
  return { status: r.status, text, json, headers: r.headers };
};
let r = await call('/api/health'); check('health', r.status === 200, r.text);
r = await call('/auth/login'); check('login page', r.status === 200 && r.text.includes('ProofLead')); check('policy header', !!r.headers.get('content-security-policy'));
r = await call('/api/core/v1/fields?entity=person'); check('core needs a session', r.status === 401, r.status);
r = await call('/api/auth/join', { method: 'POST', body: { name: 'Check Person', email, password, team: `Check ${id}` } });
check('sign up', r.status === 201, `${r.status} ${r.text}`);
r = await call('/api/auth/login', { method: 'POST', body: { email, password } }); check('login refused before confirmation', r.status === 403, `${r.status} ${r.text}`);
let link;
for (let i = 0; i < 20 && !link; i++) {
  const found = await (await fetch(`${mail}/api/v1/search?query=${encodeURIComponent(`to:"${email}"`)}`)).json();
  if (found.messages?.[0]) { const m = await (await fetch(`${mail}/api/v1/message/${found.messages[0].ID}`)).json(); link = (m.HTML.match(/href="([^"]*token=[^"]*)"/) ?? [])[1]?.replaceAll('&amp;', '&'); }
  else await new Promise((d) => setTimeout(d, 500));
}
check('mail with link', !!link);
if (link) { const u = new URL(link); check('link address', u.origin === web, link); r = await call(u.pathname + u.search); check('confirm page', r.status === 200, r.status);
  // The button of the page sends this.
  r = await call('/api/auth/confirm-email', { method: 'POST', body: { token: u.searchParams.get('token') } });
  check('confirm', r.status === 200 && /email-confirmed/.test(r.json?.data?.next), `${r.status} ${r.text}`); }
r = await call('/api/auth/login', { method: 'POST', body: { email, password } }); check('sign in', r.status === 200, `${r.status} ${r.text}`);
cookie = r.headers.getSetCookie().map((c) => c.split(';')[0]).join('; ');
r = await call('/api/teams'); const team = r.json?.data?.[0]; check('team', r.status === 200 && !!team, r.text);
r = await call('/api/core/v1/fields?entity=person', { headers: { 'x-account-id': team?.id } }); console.log('core /v1/fields?entity=person', r.status, r.text.slice(0, 200)); check('core answers through the proxy', r.status === 200, r.text);
r = await call('/api/core/v1/fields?entity=person', { headers: { 'x-account-id': crypto.randomUUID() } }); check('other account gives 403', r.status === 403, r.status);
r = await call('/api/core/v1/admin/fields', { headers: { 'x-account-id': team?.id } }); check('admin route refused', [403, 404].includes(r.status), r.status);
for (const page of ['', '/fields', '/audit']) { r = await call(`/admin${page}`); check(`admin page ${page || '/'} hidden`, r.status === 404, r.status); }
r = await call('/api/brand'); check('brand from the core service', r.json?.data?.product_name === 'ProofLead', r.text);
r = await call(`/teams/${team?.slug}/settings`); check('team page', r.status === 200, r.status);

// The public API and the MCP server. A proxy sends their paths to the core service, so a server without a proxy has none.
const publicApi = async () => {
  r = await call('/api/v1/openapi.json'); check('the public API answers', r.status === 200 && !!r.json?.openapi, `${r.status} ${r.text.slice(0, 200)}`);
  r = await call('/api/v1/fields'); check('the public API needs a key', r.status === 401 && r.headers.get('www-authenticate') === 'Bearer', r.status);
  r = await call('/api/core/v1/api-keys', { method: 'POST', headers: { 'x-account-id': team.id }, body: { name: 'Check', scopes: ['search'] } });
  check('key made', r.status === 201, r.status);
  const headers = { cookie: '', authorization: `Bearer ${r.json?.token}`, accept: 'application/json, text/event-stream' };
  r = await call('/api/v1/fields', { headers }); check('the public API takes the key', r.status === 200 && Array.isArray(r.json), `${r.status} ${r.text.slice(0, 200)}`);
  const body = { jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'check', version: '1' } } };
  r = await call('/mcp', { method: 'POST', body }); check('the MCP server needs a key', r.status === 401, r.status);
  r = await call('/mcp', { method: 'POST', body, headers }); check('the MCP server takes the key', r.status === 200 && r.text.includes('serverInfo'), `${r.status} ${r.text.slice(0, 200)}`);
  // The sign-in of an assistant with OAuth, up to the tokens.
  r = await call('/mcp', { method: 'POST', body }); const about = /resource_metadata="([^"]+)"/.exec(r.headers.get('www-authenticate') ?? '')?.[1];
  check('the MCP server shows its sign-in', about === `${web}/.well-known/oauth-protected-resource/mcp`, about);
  r = await call('/.well-known/oauth-protected-resource/mcp'); check('the MCP resource document', r.json?.resource === `${web}/mcp` && r.json?.authorization_servers?.[0] === `${web}/oauth`, `${r.status} ${r.text.slice(0, 200)}`);
  r = await call('/.well-known/oauth-authorization-server/oauth'); check('the OAuth server document', r.json?.issuer === `${web}/oauth` && r.json?.token_endpoint === `${web}/oauth/token`, `${r.status} ${r.text.slice(0, 200)}`);
  const back = 'http://localhost:9/callback', verifier = randomBytes(32).toString('base64url');
  r = await call('/oauth/register', { method: 'POST', body: { client_name: 'Check', redirect_uris: [back] } }); check('an assistant registers', r.status === 201, `${r.status} ${r.text.slice(0, 200)}`);
  const client = r.json?.client_id, challenge = createHash('sha256').update(verifier).digest('base64url');
  r = await call(`/oauth/authorize?${new URLSearchParams({ client_id: client, response_type: 'code', redirect_uri: back, code_challenge: challenge, code_challenge_method: 'S256' })}`);
  const page = r.headers.get('location') ?? ''; check('the sign-in opens the page', page.startsWith(`${web}/connect?request=`), `${r.status} ${page}`);
  r = await call(page.slice(web.length)); check('the page shows the assistant', r.status === 200 && r.text.includes('http://localhost:9'), r.status);
  r = await call(`/api/core/v1/connections/requests/${page.split('=')[1]}/allow`, { method: 'POST', headers: { 'x-account-id': team.id }, body: { scopes: ['search'] } }); check('the owner allows it', r.status === 200, `${r.status} ${r.text.slice(0, 200)}`);
  const code = r.json && new URL(r.json.url).searchParams.get('code');
  r = await fetch(`${web}/oauth/token`, { method: 'POST', body: new URLSearchParams({ grant_type: 'authorization_code', client_id: client, code, code_verifier: verifier, redirect_uri: back }) });
  const token = (await r.json()).access_token; check('the assistant gets a token', r.status === 200 && !!token, r.status);
  r = await call('/mcp', { method: 'POST', body, headers: { ...headers, authorization: `Bearer ${token}` } }); check('the MCP server takes the token', r.status === 200, r.status);
  r = await call('/api/v1/fields', { headers: { ...headers, authorization: `Bearer ${token}` } }); check('the public API refuses the token', r.status === 401, r.status);
  // A tool that reads the account, so this also tests the database rights of a key.
  r = await call('/mcp', { method: 'POST', headers, body: { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'list_fields', arguments: {} } } });
  check('an MCP tool answers', r.status === 200 && r.json?.result?.isError !== true && r.text.includes('employee_count'), `${r.status} ${r.text.slice(0, 200)}`);
  r = await call('/mcp', { method: 'POST', headers, body: { jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'search_contacts', arguments: { filters: { all: [{ field: 'title', op: 'contains', values: ['Manager'] }] } } } } });
  check('an MCP search answers', r.status === 200 && r.json?.result?.structuredContent?.total >= 0, `${r.status} ${r.text.slice(0, 200)}`);
};
if (web.startsWith('https:') && team) await publicApi();

// Codes of an authenticator app: RFC 6238 with SHA-1, 6 digits and 30 seconds.
const codeOf = (key) => {
  const bits = [...key].map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0')).join('');
  const secret = Buffer.from((bits.match(/.{8}/g) ?? []).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8); counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const digest = createHmac('sha1', secret).update(counter).digest();
  return String((digest.readUInt32BE(digest.at(-1) & 15) & 0x7fffffff) % 1e6).padStart(6, '0');
};
const importFile = async () => {
  execSync(`${process.env.STAFF_COMMAND} ${email} operations`, { stdio: ['ignore', 'ignore', 'inherit'] });
  cookie = '';
  r = await call('/api/auth/login', { method: 'POST', body: { email, password } });
  cookie = r.headers.getSetCookie().map((c) => c.split(';')[0]).join('; ');
  r = await call('/api/staff/second-factor/start', { method: 'POST', body: { password } });
  const key = r.json?.data?.secret;
  check('second factor starts', !!key, r.status);
  if (!key) return;
  r = await call('/api/staff/second-factor/confirm', { method: 'POST', body: { code: codeOf(key) } });
  check('second factor confirmed', r.status === 200, `${r.status} ${r.text}`);
  // The confirmation can change the session.
  const changed = r.headers.getSetCookie().map((c) => c.split(';')[0]); if (changed.length) cookie = changed.join('; ');
  const imports = '/api/core/v1/admin/imports';
  const text = `First Name,Last Name,Company,Email,Country\nAsha,Rao,Acme,asha-${id}@acme.example,India\nRavi,Shah,Acme,ravi-${id}@acme.example,India\nAsha,Rao,Acme,asha-${id}@acme.example,India\n`;
  r = await call(imports, { method: 'POST', body: { filename: 'check.csv', size_bytes: text.length, source_name: 'Check' } });
  const batch = `${imports}/${r.json?.id}`;
  check('import made', r.status === 201, `${r.status} ${r.text}`);
  const part = await fetch(`${web}${batch}/parts/1`, { method: 'PUT', body: text, headers: { origin: web, cookie, 'content-type': 'application/octet-stream' } });
  check('import part', part.status === 204, part.status);
  r = await call(`${batch}/complete`, { method: 'POST' });
  const until = async (...states) => {
    for (let i = 0; i < 60; i++) { r = await call(batch); if (states.includes(r.json?.status)) break; await new Promise((d) => setTimeout(d, 500)); }
    return r.json;
  };
  const step = (path, more = {}) => call(`${batch}/${path}`, { method: 'POST', body: { version: r.json.version, ...more } });
  let now = await until('mapping', 'failed');
  check('the worker reads the file', now?.status === 'mapping' && now.columns.length === 5, r.text.slice(0, 200));
  const keys = ['first_name', 'last_name', 'company_name', 'primary_email', 'country'];
  r = await call(`${batch}/mapping`, { method: 'PUT', body: { version: now.version, mapping: keys.map((key, position) => ({ position, action: 'map', key })) } });
  check('mapping without problems', r.status === 200 && !Object.keys(r.json.problems).length, r.text.slice(0, 200));
  await step('dry-run'); await until('ready', 'failed');
  await step('start'); now = await until('done', 'failed');
  check('import counts', now?.status === 'done' && now.counts.created === 2 && now.counts.merged === 1, JSON.stringify(now?.counts));
  // The worker copies the records to the search. An undo removes them there too.
  const found = async (wanted) => {
    const filters = { all: [{ field: 'import_batch', op: 'is', values: [r.json?.id ?? now.id] }] };
    let answer;
    for (let i = 0; i < 60; i++) {
      answer = await call('/api/core/v1/search/person', { method: 'POST', headers: { 'x-account-id': team.id }, body: { filters, columns: ['full_name', 'primary_email'] } });
      if (answer.json?.total === wanted) break; await new Promise((d) => setTimeout(d, 1000));
    }
    return answer;
  };
  // With closed markets, no customer can find a person. The worker first gets time for the copy.
  const open = process.env.MARKETS !== 'closed';
  if (!open) await new Promise((d) => setTimeout(d, 15000));
  let search = await found(open ? 2 : 0);
  check(open ? 'the search finds the records' : 'the search hides the closed markets', search.status === 200 && search.json?.rows?.length === (open ? 2 : 0), `${search.status} ${search.text.slice(0, 200)}`);
  check('the search hides the emails', search.status === 200 && !search.text.includes(id), 'an email is visible');
  await step('undo', { reason: 'The check is complete' }); now = await until('undone', 'failed');
  check('import undone', now?.status === 'undone', now?.status);
  search = await found(0);
  check('the search does not find them after the undo', search.json?.total === 0, search.text.slice(0, 200));
};
if (process.env.STAFF_COMMAND) await importFile();
process.exit(failed ? 1 : 0);
