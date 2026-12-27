import { readdirSync } from 'node:fs';
import path from 'node:path';
import { prisma } from '@/lib/prisma';
import { createUser, sessionCookie } from '../core/support';
import { type CallOptions, call, route } from '../support';
import {
  activeCookie,
  createStaff,
  createStaffWithFactor,
  guard,
  staffCall,
} from './support';

afterAll(() => prisma.$disconnect());

const filesOf = (folder: string) =>
  readdirSync(path.join(__dirname, '../../pages', folder), {
    recursive: true,
    encoding: 'utf8',
  })
    .filter((name) => /\.tsx?$/.test(name))
    .map((name) => name.replace(/\.tsx?$/, ''));

// Runs getServerSideProps of a page, or of a guard, for the person with this cookie.
const open = (
  getServerSideProps: (context: any) => Promise<any>,
  cookie?: string
) => {
  const [name, value] = (cookie ?? 'none=').split('=');
  const req = { headers: { cookie }, cookies: { [name]: value } };
  return getServerSideProps({ req, res: {}, query: {} });
};
const pageProps = (name: string) =>
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  require(`../../pages/admin/${name}`).getServerSideProps;

const strangers = async () => {
  const disabled = await createStaffWithFactor('operations');
  const cookie = await activeCookie(disabled.id);
  await prisma.staffMember.update({
    where: { userId: disabled.id },
    data: { disabledAt: new Date() },
  });
  return [undefined, await sessionCookie((await createUser()).id), cookie];
};

it('finds the staff pages and routes', () => {
  expect(filesOf('admin')).toContain('security');
  expect(filesOf('api/staff').length).toBeGreaterThan(5);
});

it('gives 404 to each other person, for each staff page', async () => {
  for (const cookie of await strangers())
    for (const name of filesOf('admin'))
      expect(await open(pageProps(name), cookie)).toEqual({ notFound: true });
});

it('gives the same 404 to each other person, for each staff route', async () => {
  const replies = new Set<string>();
  const add = async (name: string, options: CallOptions) => {
    const { status, headers, body } = await call(route(name), options);
    expect([name, options.method, status]).toEqual([name, options.method, 404]);
    delete headers.date;
    if (options.method !== 'HEAD')
      replies.add(JSON.stringify({ headers, body }));
  };
  for (const cookie of await strangers())
    for (const name of [
      ...filesOf('api/staff').map((file) => `staff/${file}`),
      // The route of all addresses that do not exist.
      '[...missing]',
    ])
      for (const method of [
        'GET',
        'HEAD',
        'POST',
        'PATCH',
        'DELETE',
        'OPTIONS',
      ])
        await add(name, {
          method,
          cookie,
          query: { id: 'x' },
          headers: method === 'DELETE' ? { origin: 'http://evil.example' } : {},
        });
  expect(replies.size).toBe(1);
  const [reply] = Array.from(replies, (text) => JSON.parse(text));
  expect(reply.headers.allow).toBeUndefined();
  expect(reply.headers['set-cookie']).toBeUndefined();
  expect(reply.body).toBe(
    '{"error":{"code":"not_found","message":"Not found.","fields":{}}}'
  );
});

describe('staff without a second factor', () => {
  it('can open only the security page', async () => {
    const cookies = [
      await sessionCookie((await createStaff('operations')).id),
      await sessionCookie((await createStaffWithFactor('operations')).id),
    ];
    for (const cookie of cookies) {
      const security = await open(pageProps('security'), cookie);
      expect(security.props.staff.role).toBe('operations');
      expect(await open(guard().staffPage(), cookie)).toEqual({
        redirect: { destination: '/admin/security', permanent: false },
      });
      const [name, value] = cookie.split('=');
      await expect(
        guard().requireStaff({ headers: {}, cookies: { [name]: value } }, {})
      ).rejects.toMatchObject({ status: 403, code: 'mfa_required' });
    }
  });

  it('sees its own state', async () => {
    const { id } = await createStaff('finance');
    const reply = await staffCall('me', await sessionCookie(id));
    expect(reply.json).toEqual({
      data: { id, role: 'finance', secondFactor: 'missing', activeUntil: null },
    });
    const other = await staffCall(
      'me',
      await sessionCookie((await createStaffWithFactor('finance')).id)
    );
    expect(other.json.data.secondFactor).toBe('needed');
  });

  it('has no rights from a row that is older than the second factor', async () => {
    const { id } = await createStaff('operations');
    const reply = await staffCall('me', await activeCookie(id));
    expect(reply.json.data).toMatchObject({
      secondFactor: 'missing',
      activeUntil: null,
    });
  });
});

describe('staff with a second factor', () => {
  it('opens the pages of its role', async () => {
    const until = new Date(Date.now() + 60_000);
    const { id } = await createStaffWithFactor('support');
    const cookie = await activeCookie(id, until);
    const staff = {
      role: 'support',
      secondFactor: 'active',
      activeUntil: until.toISOString(),
    };
    const { staffPage } = guard();
    // The null stops the request of the browser for the login session.
    const good = { props: { staff, session: null } };
    expect(await open(staffPage(), cookie)).toEqual(good);
    expect(await open(staffPage('finance', 'support'), cookie)).toEqual(good);
    expect(await open(staffPage('finance'), cookie)).toEqual({
      notFound: true,
    });
    expect((await staffCall('me', cookie)).json).toEqual({
      data: { id, ...staff },
    });
    const members = await staffCall('members', cookie);
    expect(members.status).toBe(403);
    expect(members.json.error.code).toBe('forbidden');
  });

  it('loses the second factor at its end', async () => {
    const { id } = await createStaffWithFactor('support');
    const cookie = await activeCookie(id, new Date(Date.now() - 1));
    expect((await staffCall('me', cookie)).json.data).toMatchObject({
      secondFactor: 'needed',
      activeUntil: null,
    });
  });
});
