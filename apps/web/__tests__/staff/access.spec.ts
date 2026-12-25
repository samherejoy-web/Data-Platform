import { readdirSync } from 'node:fs';
import path from 'node:path';
import { prisma } from '@/lib/prisma';
import { createUser, sessionCookie } from '../core/support';
import { call, route } from '../support';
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
  const bodies = new Set<string>();
  for (const cookie of await strangers())
    for (const name of [...filesOf('api/staff'), '[[...path]]'])
      for (const method of ['GET', 'POST', 'PATCH', 'DELETE', 'OPTIONS']) {
        const reply = await call(route(`staff/${name}`), {
          method,
          cookie,
          query: { id: 'x' },
          headers: method === 'DELETE' ? { origin: 'http://evil.example' } : {},
        });
        expect([name, method, reply.status]).toEqual([name, method, 404]);
        expect(reply.headers.allow).toBeUndefined();
        expect(reply.headers['set-cookie']).toBeUndefined();
        bodies.add(reply.body);
      }
  expect(Array.from(bodies)).toEqual([
    '{"error":{"code":"not_found","message":"Not found.","fields":{}}}',
  ]);
});

it('gives 404 to staff for a route that does not exist', async () => {
  const cookie = await activeCookie((await createStaff('support')).id);
  expect((await staffCall('[[...path]]', cookie)).status).toBe(404);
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
    const reply = await staffCall(
      'me',
      await sessionCookie((await createStaff('finance')).id)
    );
    expect(reply.json).toEqual({
      data: { role: 'finance', secondFactor: 'missing', activeUntil: null },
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
    expect((await staffCall('me', cookie)).json).toEqual({ data: staff });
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
