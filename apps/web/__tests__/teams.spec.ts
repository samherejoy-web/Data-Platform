import { randomUUID } from 'node:crypto';
import { type Prisma, Role } from '@prisma/client';
import * as team from 'pages/api/teams/[slug]/index';
import * as invitations from 'pages/api/teams/[slug]/invitations';
import * as members from 'pages/api/teams/[slug]/members';
import * as checkout from 'pages/api/teams/[slug]/payments/create-checkout-session';
import * as portal from 'pages/api/teams/[slug]/payments/create-portal-link';
import * as products from 'pages/api/teams/[slug]/payments/products';
import env from '@/lib/env';
import { prisma } from '@/lib/prisma';
import {
  addMember,
  createTeam,
  createUser,
  sessionCookie,
} from './core/support';
import { type CallOptions, call } from './support';

let ours: Awaited<ReturnType<typeof createTeam>>;

beforeEach(async () => {
  ours = await createTeam();
});

afterAll(() => prisma.$disconnect());

const person = async (role: Role, teamId = ours.id) => {
  const user = await createUser();
  await addMember(teamId, user.id, role);
  return { ...user, cookie: await sessionCookie(user.id) };
};

const as =
  (user: { cookie: string }) =>
  (route: object, method: string, options: CallOptions = {}) =>
    call(route, {
      method,
      cookie: user.cookie,
      ...options,
      query: { slug: ours.slug, ...options.query },
    });

const invite = (invitedBy: string, role: Role, email: string | null = null) =>
  prisma.invitation.create({
    data: {
      teamId: ours.id,
      invitedBy,
      role,
      email,
      sentViaEmail: email !== null,
      token: randomUUID(),
      expires: new Date(Date.now() + 60_000),
    },
  });

const roleOf = async (userId: string) =>
  (
    await prisma.teamMember.findUnique({
      where: { teamId_userId: { teamId: ours.id, userId } },
    })
  )?.role;

describe('invitations', () => {
  const list = (user: { cookie: string }, sentViaEmail: boolean) =>
    as(user)(invitations, 'GET', {
      query: { sentViaEmail: `${sentViaEmail}` },
    });

  it('never shows the token of an invitation by email', async () => {
    const owner = await person(Role.OWNER);
    const { token } = await invite(owner.id, Role.MEMBER, 'new@guest.example');
    const reply = await list(owner, true);
    expect(reply.status).toBe(200);
    expect(reply.json.data).toHaveLength(1);
    expect(reply.body).not.toContain(token);
  });

  it('shows a link only to a person who can give its role', async () => {
    const owner = await person(Role.OWNER);
    const admin = await person(Role.ADMIN);
    const links = {
      OWNER: await invite(owner.id, Role.OWNER),
      BILLING: await invite(owner.id, Role.BILLING),
      ADMIN: await invite(owner.id, Role.ADMIN),
    };
    const seenByOwner = (await list(owner, false)).body;
    for (const link of Object.values(links))
      expect(seenByOwner).toContain(link.token);
    const seenByAdmin = (await list(admin, false)).body;
    expect(seenByAdmin).toContain(links.ADMIN.token);
    expect(seenByAdmin).not.toContain(links.OWNER.token);
    expect(seenByAdmin).not.toContain(links.BILLING.token);
  });

  it('can be cancelled by each owner, and by an admin within the role', async () => {
    const owner = await person(Role.OWNER);
    const admin = await person(Role.ADMIN);
    const cancel = async (user: { cookie: string }, by: string, role: Role) => {
      const { id } = await invite(by, role);
      const reply = await as(user)(invitations, 'DELETE', { query: { id } });
      return [reply.status, await prisma.invitation.count({ where: { id } })];
    };
    expect(await cancel(owner, admin.id, Role.ADMIN)).toEqual([200, 0]);
    expect(await cancel(admin, owner.id, Role.MEMBER)).toEqual([200, 0]);
    expect(await cancel(admin, owner.id, Role.OWNER)).toEqual([403, 1]);
    expect(await cancel(admin, owner.id, Role.BILLING)).toEqual([403, 1]);
  });

  it('cannot be cancelled from another team', async () => {
    const owner = await person(Role.OWNER);
    const { id } = await invite(owner.id, Role.MEMBER);
    const other = await createTeam();
    const stranger = await person(Role.OWNER, other.id);
    const reply = await call(invitations, {
      method: 'DELETE',
      cookie: stranger.cookie,
      query: { slug: other.slug, id },
    });
    expect(reply.status).toBe(404);
    expect(await prisma.invitation.count({ where: { id } })).toBe(1);
  });

  it.each([
    ['is removed', 'DELETE'],
    ['gets a lower role', 'PATCH'],
  ])('end when the member who made them %s', async (_name, method) => {
    const owner = await person(Role.OWNER);
    const admin = await person(Role.ADMIN);
    await invite(admin.id, Role.ADMIN);
    await invite(owner.id, Role.ADMIN);
    const reply = await as(owner)(
      members,
      method,
      method === 'DELETE'
        ? { query: { memberId: admin.id } }
        : { body: { memberId: admin.id, role: 'MEMBER' } }
    );
    expect(reply.status).toBe(200);
    const left = await prisma.invitation.findMany({
      where: { teamId: ours.id },
    });
    expect(left.map((item) => item.invitedBy)).toEqual([owner.id]);
  });

  it('do not change the role of a member who accepts one', async () => {
    const owner = await person(Role.OWNER);
    const member = await person(Role.MEMBER);
    for (const [user, role] of [
      [owner, Role.MEMBER],
      [member, Role.ADMIN],
    ] as const) {
      const { token } = await invite(owner.id, role);
      const reply = await as(user)(invitations, 'PUT', {
        body: { inviteToken: token },
      });
      expect(reply.status).toBe(204);
    }
    expect(await roleOf(owner.id)).toBe('OWNER');
    expect(await roleOf(member.id)).toBe('MEMBER');
  });
});

describe('two requests at one time', () => {
  // Holds the lock of the team until the function ends.
  const during = async (
    start: () => Promise<{ status: number }>,
    change: (tx: Prisma.TransactionClient) => Promise<unknown>
  ) => {
    const { reply } = await prisma.$transaction(async (tx) => {
      await tx.$queryRaw`SELECT 1 FROM "Team" WHERE "id" = ${ours.id} FOR UPDATE`;
      const reply = start();
      await new Promise((resolve) => setTimeout(resolve, 700));
      await change(tx);
      return { reply };
    });
    return (await reply).status;
  };

  it('a cancelled invitation gives no membership', async () => {
    const owner = await person(Role.OWNER);
    const guest = await createUser();
    const cookie = await sessionCookie(guest.id);
    const { id, token } = await invite(owner.id, Role.MEMBER);
    const status = await during(
      () =>
        as({ cookie })(invitations, 'PUT', { body: { inviteToken: token } }),
      (tx) => tx.invitation.delete({ where: { id } })
    );
    expect(status).toBe(404);
    expect(await roleOf(guest.id)).toBeUndefined();
  });

  it('a person who loses the role makes no invitation', async () => {
    const admin = await person(Role.ADMIN);
    const status = await during(
      () =>
        as(admin)(invitations, 'POST', {
          body: { role: 'ADMIN', sentViaEmail: false, domains: '' },
        }),
      (tx) =>
        tx.teamMember.updateMany({
          where: { userId: admin.id },
          data: { role: Role.MEMBER },
        })
    );
    expect(status).toBe(403);
    expect(await prisma.invitation.count({ where: { teamId: ours.id } })).toBe(
      0
    );
  });
});

it.each(['C++', '!!!', '日本語'])(
  'refuses the address %s, because the team would have no page',
  async (slug) => {
    const owner = await person(Role.OWNER);
    const reply = await as(owner)(team, 'PUT', {
      body: { name: 'Test Team', slug, domain: '' },
    });
    expect(reply.status).toBe(422);
    expect(reply.json.error.fields.slug).toBeTruthy();
  }
);

describe('roles', () => {
  it('lets only an owner give the role BILLING', async () => {
    const owner = await person(Role.OWNER);
    const admin = await person(Role.ADMIN);
    const member = await person(Role.MEMBER);
    const change = { memberId: member.id, role: 'BILLING' };
    const link = { role: 'BILLING', sentViaEmail: false };
    expect((await as(admin)(members, 'PATCH', { body: change })).status).toBe(
      403
    );
    expect((await as(admin)(invitations, 'POST', { body: link })).status).toBe(
      403
    );
    expect(await roleOf(member.id)).toBe('MEMBER');
    expect((await as(owner)(members, 'PATCH', { body: change })).status).toBe(
      200
    );
    expect((await as(owner)(invitations, 'POST', { body: link })).status).toBe(
      204
    );
  });

  it('keeps the last owner', async () => {
    const owner = await person(Role.OWNER);
    const act = as(owner);
    for (const reply of [
      await act(members, 'PATCH', {
        body: { memberId: owner.id, role: 'MEMBER' },
      }),
      await act(members, 'DELETE', { query: { memberId: owner.id } }),
      await act(members, 'PUT'),
    ]) {
      expect(reply.status).toBe(409);
      expect(reply.json.error.code).toBe('last_owner');
    }
    expect(await roleOf(owner.id)).toBe('OWNER');
  });

  it('keeps one owner when two owners leave at the same time', async () => {
    for (let round = 0; round < 5; round++) {
      ours = await createTeam();
      const owners = [await person(Role.OWNER), await person(Role.OWNER)];
      await Promise.all([
        as(owners[0])(members, 'PUT'),
        as(owners[1])(members, 'PATCH', {
          body: { memberId: owners[1].id, role: 'MEMBER' },
        }),
      ]);
      const left = await prisma.teamMember.count({
        where: { teamId: ours.id, role: 'OWNER' },
      });
      expect(left).toBe(1);
    }
  });

  it('lets a member leave a team that has one owner', async () => {
    await person(Role.OWNER);
    const member = await person(Role.MEMBER);
    expect((await as(member)(members, 'PUT')).status).toBe(200);
    expect(await roleOf(member.id)).toBeUndefined();
  });
});

describe('payments', () => {
  const routes = [
    [products, 'GET', undefined],
    [portal, 'POST', {}],
    [checkout, 'POST', { price: 'price_1' }],
  ] as const;

  afterEach(() => {
    env.teamFeatures.payments = false;
  });

  it('do not exist when they are off', async () => {
    env.teamFeatures.payments = false;
    const owner = await person(Role.OWNER);
    for (const [route, method, body] of routes)
      expect((await as(owner)(route, method, { body })).status).toBe(404);
  });

  it.each([Role.MEMBER, Role.ADMIN])('refuse the role %s', async (role) => {
    env.teamFeatures.payments = true;
    const user = await person(role);
    for (const [route, method, body] of routes)
      expect((await as(user)(route, method, { body })).status).toBe(403);
  });

  it.each([Role.OWNER, Role.BILLING])('accept the role %s', async (role) => {
    env.teamFeatures.payments = true;
    await prisma.team.update({
      where: { id: ours.id },
      data: { billingId: `cus_${ours.id}` },
    });
    const reply = await as(await person(role))(products, 'GET');
    expect(reply.status).toBe(200);
    expect(reply.json.data.subscriptions).toEqual([]);
  });
});

describe('a team', () => {
  it('can be deleted by an owner, and then nobody can read it', async () => {
    const owner = await person(Role.OWNER);
    const member = await person(Role.MEMBER);
    expect((await as(member)(team, 'DELETE')).status).toBe(403);
    expect((await as(owner)(team, 'DELETE')).status).toBe(204);
    expect(await prisma.team.count({ where: { id: ours.id } })).toBe(0);
    expect((await as(owner)(team, 'GET')).status).toBe(404);
  });

  it('gives 404 to a person who is not a member', async () => {
    const stranger = as(await person(Role.OWNER, (await createTeam()).id));
    for (const [route, method] of [
      [team, 'GET'],
      [team, 'DELETE'],
      [members, 'GET'],
      [invitations, 'GET'],
    ] as const) {
      const reply = await stranger(route, method, {
        query: { sentViaEmail: 'true' },
      });
      expect(reply.status).toBe(404);
      expect(reply.json).toEqual({
        error: { code: 'not_found', message: 'Not found.', fields: {} },
      });
    }
  });

  it('never shows the message of an unexpected error', async () => {
    const owner = await person(Role.OWNER);
    const log = jest.spyOn(console, 'error').mockImplementation();
    const fault = jest
      .spyOn(prisma.teamMember, 'findFirst')
      .mockRejectedValue(new Error('secret detail'));
    const reply = await as(owner)(team, 'GET');
    expect(reply.status).toBe(500);
    expect(reply.body).not.toContain('secret');
    expect(JSON.stringify(log.mock.calls)).not.toContain('secret');
    fault.mockRestore();
    log.mockRestore();
  });
});
