import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import dns from 'node:dns';
import { Role } from '@prisma/client';
import * as teamSso from 'pages/api/teams/[slug]/sso';
import jackson from '@/lib/jackson';
import env from '@/lib/env';
import { authOptions } from '@/lib/nextAuth';
import { prisma } from '@/lib/prisma';
import {
  addMember,
  createTeam,
  createUser,
  sessionCookie,
} from './core/support';
import { call, confirmDomain, samlMetadata } from './support';

const product = env.jackson.productId;

afterAll(async () => {
  await prisma.$disconnect();
});

const newDomain = () => `${randomUUID()}.example`;

const teamWithDomain = async () => {
  const team = await createTeam();
  const domain = newDomain();
  await confirmDomain(team.id, domain);
  return { ...team, domain };
};

const createMember = async (teamId: string, role: Role, email?: string) => {
  const user = email
    ? await prisma.user.create({
        data: { name: 'Member', email, emailVerified: new Date() },
      })
    : await createUser();
  await addMember(teamId, user.id, role);
  return user;
};

describe('the sign-in from an identity provider', () => {
  // What NextAuth calls after the identity provider answered.
  const signIn = async (
    teamId: string,
    email: string,
    claims: object = {},
    connection = 'connection-1'
  ) => {
    const options = authOptions;
    const provider = {
      ...(options.providers.find((item) => item.id === 'boxyhq-saml') as any),
    };
    const profile = {
      id: 'external-1',
      email,
      firstName: 'New',
      lastName: 'Person',
      requested: { tenant: teamId, connection },
      ...claims,
    };
    const user = (provider.options?.profile ?? provider.profile)(profile);
    const accepted = await options.callbacks!.signIn!({
      user,
      account: {
        provider: 'boxyhq-saml',
        providerAccountId: user.id,
        type: 'oauth',
      },
      profile: profile as any,
    });
    const account = await prisma.account.findUnique({
      where: {
        provider_providerAccountId: {
          provider: 'boxyhq-saml',
          providerAccountId: user.id,
        },
      },
    });
    return { accepted, userId: account?.userId };
  };

  const roleOf = async (teamId: string, userId: string) =>
    (
      await prisma.teamMember.findUnique({
        where: { teamId_userId: { teamId, userId } },
      })
    )?.role;

  it('cannot sign in a user of a domain that the team does not own', async () => {
    const attacker = await teamWithDomain();
    const victimTeam = await teamWithDomain();
    const victim = await createMember(
      victimTeam.id,
      Role.OWNER,
      `victim@${victimTeam.domain}`
    );
    for (const email of [
      victim.email,
      victim.email.toUpperCase(),
      `"x@${attacker.domain}"@${victimTeam.domain}`,
      `victim@${victimTeam.domain} `,
    ]) {
      const { accepted } = await signIn(attacker.id, email);
      expect(accepted).toBe(false);
    }
    expect(await prisma.account.count({ where: { userId: victim.id } })).toBe(
      0
    );
  });

  it('cannot make a user for a domain that nobody confirmed', async () => {
    const team = await createTeam();
    const email = `new@${newDomain()}`;
    expect((await signIn(team.id, email)).accepted).toBe(false);
    expect(await prisma.user.count({ where: { email } })).toBe(0);
  });

  it('makes a new user a member of the team', async () => {
    const team = await teamWithDomain();
    const { accepted, userId } = await signIn(team.id, `new@${team.domain}`);
    expect(accepted).toBe(true);
    expect(await roleOf(team.id, userId as string)).toBe('MEMBER');
  });

  it('signs in an existing user of two teams, and changes no other team', async () => {
    const team = await teamWithDomain();
    const other = await teamWithDomain();
    const user = await createMember(
      other.id,
      Role.ADMIN,
      `both@${team.domain}`
    );
    const { accepted, userId } = await signIn(team.id, user.email, {
      groups: ['admin', 'owner'],
    });
    expect(accepted).toBe(true);
    expect(userId).toBe(user.id);
    expect(await roleOf(other.id, user.id)).toBe('ADMIN');
    expect(await roleOf(team.id, user.id)).toBe('ADMIN');
    expect(await prisma.teamMember.count({ where: { userId } })).toBe(2);
  });

  it('keeps both roles of a person who is in both teams', async () => {
    const team = await teamWithDomain();
    const other = await teamWithDomain();
    const user = await createMember(team.id, Role.MEMBER, `m@${team.domain}`);
    await addMember(other.id, user.id, Role.OWNER);
    const { userId } = await signIn(team.id, user.email, { groups: ['admin'] });
    expect(userId).toBe(user.id);
    expect(await roleOf(team.id, user.id)).toBe('MEMBER');
    expect(await roleOf(other.id, user.id)).toBe('OWNER');
  });

  it('never gives the role OWNER', async () => {
    const team = await teamWithDomain();
    const { userId } = await signIn(team.id, `boss@${team.domain}`, {
      roles: ['OWNER'],
      groups: ['owner'],
    });
    expect(await roleOf(team.id, userId as string)).toBe('MEMBER');
  });

  it.each([
    [Role.MEMBER, 'admin'],
    [Role.OWNER, 'member'],
  ])('does not change the role %s of a member', async (role, group) => {
    const team = await teamWithDomain();
    const user = await createMember(team.id, role, `m@${team.domain}`);
    const { accepted } = await signIn(team.id, user.email, { groups: [group] });
    expect(accepted).toBe(true);
    expect(await roleOf(team.id, user.id)).toBe(role);
  });

  it('keeps the external IDs of two connections apart', async () => {
    const first = await teamWithDomain();
    const second = await teamWithDomain();
    const one = await signIn(first.id, `a@${first.domain}`, {}, 'c-1');
    const two = await signIn(second.id, `b@${second.domain}`, {}, 'c-2');
    const three = await signIn(first.id, `c@${first.domain}`, {}, 'c-3');
    expect(new Set([one.userId, two.userId, three.userId]).size).toBe(3);
  });

  it('refuses an external ID that now has a different email', async () => {
    const team = await teamWithDomain();
    await signIn(team.id, `first@${team.domain}`);
    const { accepted } = await signIn(team.id, `second@${team.domain}`);
    expect(accepted).toBe(false);
  });

  it('removes the password of an account that nobody confirmed', async () => {
    const team = await teamWithDomain();
    const email = `early@${team.domain}`;
    await prisma.user.create({
      data: { name: 'Attacker', email, password: 'a-hash' },
    });
    expect((await signIn(team.id, email)).accepted).toBe(true);
    const user = await prisma.user.findUniqueOrThrow({ where: { email } });
    expect(user.password).toBeNull();
    expect(user.emailVerified).not.toBeNull();
  });

  it('does not link accounts by email', () => {
    for (const provider of authOptions.providers) {
      const { options } = provider as any;
      expect(options.allowDangerousEmailAccountLinking).toBeFalsy();
    }
  });
});

describe('the SSO connections of a team', () => {
  let team: Awaited<ReturnType<typeof teamWithDomain>>;
  let other: Awaited<ReturnType<typeof teamWithDomain>>;
  let cookie: string;
  let otherConnection: { clientID: string; clientSecret: string };

  const make = async (tenant: string) =>
    (await jackson()).apiController.createSAMLConnection({
      tenant,
      product,
      defaultRedirectUrl: 'http://web.example/auth/idp-login',
      redirectUrl: 'http://web.example',
      rawMetadata: samlMetadata(`https://idp.example/${randomUUID()}`),
    });
  const count = async (tenant: string) =>
    (
      await (
        await jackson()
      ).apiController.getConnections({
        tenant,
        product,
      })
    ).length;
  const request = (method: string, query: object = {}, body?: unknown) =>
    call(teamSso, {
      method,
      query: { slug: team.slug, ...query },
      body,
      cookie,
    });

  beforeEach(async () => {
    team = await teamWithDomain();
    other = await teamWithDomain();
    const admin = await createMember(team.id, Role.ADMIN);
    cookie = await sessionCookie(admin.id);
    otherConnection = await make(other.id);
  });

  it('cannot delete the connection of another team', async () => {
    const own = await make(team.id);
    const { clientID, clientSecret } = otherConnection;
    for (const query of [
      { tenant: other.id, product },
      { clientID, clientSecret },
      { clientID: [own.clientID, clientID], clientSecret },
      { clientID: own.clientID, tenant: other.id, product, clientSecret: 'x' },
      { clientID: '', tenant: other.id, product },
      { clientID: 'unknown', tenant: other.id, product },
    ]) {
      await request('DELETE', query);
      expect(await count(other.id)).toBe(1);
    }
  });

  it('deletes only the named connection of the team', async () => {
    const [first, second] = [await make(team.id), await make(team.id)];
    const reply = await request('DELETE', { clientID: first.clientID });
    expect(reply.status).toBe(204);
    const { apiController } = await jackson();
    const left = await apiController.getConnections({
      tenant: team.id,
      product,
    });
    expect(left.map((item) => item.clientID)).toEqual([second.clientID]);
  });

  it('cannot read or change the connection of another team', async () => {
    const own = await make(team.id);
    const { clientID, clientSecret } = otherConnection;
    for (const query of [{ clientID }, { clientID: [own.clientID, clientID] }])
      expect(JSON.stringify((await request('GET', query)).body)).not.toContain(
        clientSecret
      );
    const change = { clientSecret, name: 'Changed', isSAML: true };
    for (const body of [
      { ...change, clientID },
      { ...change, clientID: [clientID] },
      { ...change, tenant: other.id },
    ])
      expect((await request('PATCH', {}, body)).status).toBeGreaterThanOrEqual(
        400
      );
    const { apiController } = await jackson();
    const [saved] = await apiController.getConnections({ clientID });
    expect(saved.name).not.toBe('Changed');
  });

  it('passes only known values to the SSO library', async () => {
    const reply = await request(
      'POST',
      {},
      {
        encodedRawMetadata: Buffer.from(
          samlMetadata(`https://idp.example/${randomUUID()}`)
        ).toString('base64'),
        name: 'Ours',
        tenant: other.id,
        redirectUrl: 'http://evil.example',
        defaultRedirectUrl: 'http://evil.example',
        acsUrlOverride: 'http://evil.example',
        samlAudienceOverride: 'evil',
      }
    );
    expect(reply.status).toBe(201);
    const { apiController } = await jackson();
    const [saved] = await apiController.getConnections({
      tenant: team.id,
      product,
    });
    expect(saved.name).toBe('Ours');
    expect(JSON.stringify(saved)).not.toContain('evil');
    expect(await count(other.id)).toBe(1);
  });

  it('refuses an identity provider that a different team uses', async () => {
    const rawMetadata = samlMetadata(`https://idp.example/${randomUUID()}`);
    await (
      await jackson()
    ).apiController.createSAMLConnection({
      tenant: other.id,
      product,
      defaultRedirectUrl: 'http://web.example/auth/idp-login',
      redirectUrl: 'http://web.example',
      rawMetadata,
    });
    const reply = await request('POST', {}, { rawMetadata });
    expect(reply.status).toBe(409);
    expect(reply.json.error.code).toBe('provider_in_use');
    expect(await count(team.id)).toBe(0);
    expect(await count(other.id)).toBe(2);
  });

  it('refuses a connection when the team has no confirmed domain', async () => {
    await prisma.teamDomain.deleteMany({ where: { teamId: team.id } });
    const reply = await request(
      'POST',
      {},
      { rawMetadata: samlMetadata(`https://idp.example/${randomUUID()}`) }
    );
    expect(reply.status).toBe(409);
    expect(reply.json.error.code).toBe('no_confirmed_domain');
    expect(await count(team.id)).toBe(0);
  });

  describe('metadata URLs', () => {
    afterEach(() => jest.restoreAllMocks());

    it.each([
      'http://idp.example/metadata',
      'https://localhost/metadata',
      'https://127.0.0.1/metadata',
      'https://2130706433/metadata',
      'https://[::1]/metadata',
      'https://[::ffff:10.0.0.1]/metadata',
      'https://169.254.169.254/latest/meta-data',
      'https://10.1.2.3/metadata',
      'https://0.0.0.0/metadata',
      'file:///etc/passwd',
    ])('refuses %s', async (url) => {
      for (const body of [
        { metadataUrl: url },
        { oidcDiscoveryUrl: url, oidcClientId: 'a', oidcClientSecret: 'b' },
      ]) {
        const reply = await request('POST', {}, body);
        expect(reply.status).toBe(422);
        expect(reply.json.error.code).toBe('bad_url');
      }
      expect(await count(team.id)).toBe(0);
    });

    it('refuses a host name that points to a private address', async () => {
      const real = dns.lookup;
      const lookup = jest.spyOn(dns, 'lookup').mockImplementation(((
        name: string,
        options: any,
        callback: (error: null, addresses: object[]) => void
      ) =>
        name === 'idp.example'
          ? callback(null, [
              { address: '93.184.215.14', family: 4 },
              { address: '192.168.1.1', family: 4 },
            ])
          : real(name, options, callback as any)) as any);
      const reply = await request(
        'POST',
        {},
        { metadataUrl: 'https://idp.example/metadata' }
      );
      expect(lookup).toHaveBeenCalledWith(
        'idp.example',
        expect.anything(),
        expect.anything()
      );
      lookup.mockRestore();
      expect(reply.status).toBe(422);
      expect(reply.json.error.code).toBe('bad_url');
    });

    it('refuses a private endpoint in OIDC metadata', async () => {
      const at = (host: string, path: string) => `https://${host}/${path}`;
      const reply = await request(
        'POST',
        {},
        {
          oidcMetadata: JSON.stringify({
            issuer: at('8.8.8.8', ''),
            authorization_endpoint: at('8.8.8.8', 'a'),
            token_endpoint: at('10.0.0.1', 't'),
            userinfo_endpoint: at('8.8.8.8', 'u'),
            jwks_uri: at('8.8.8.8', 'k'),
          }),
          oidcClientId: 'a',
          oidcClientSecret: 'b',
        }
      );
      expect(reply.status).toBe(422);
      expect(reply.json.error.code).toBe('bad_url');
    });
  });
});

describe('the command that confirms a domain', () => {
  const run = (...args: string[]) =>
    spawnSync('npm', ['run', '-s', 'team:domain', '--', ...args], {
      encoding: 'utf8',
    });

  it('confirms a domain for one team only', async () => {
    const [first, second] = [await createTeam(), await createTeam()];
    const domain = newDomain();
    expect(run(first.slug, domain.toUpperCase()).status).toBe(0);
    const row = await prisma.teamDomain.findUniqueOrThrow({
      where: { domain },
    });
    expect(row).toMatchObject({ teamId: first.id });
    expect(row.confirmedBy).toBeTruthy();
    expect(run(second.slug, domain).status).toBe(1);
    expect((await prisma.teamDomain.findMany()).length).toBeGreaterThan(0);
    expect(
      await prisma.teamDomain.count({ where: { teamId: second.id } })
    ).toBe(0);
  });

  it('refuses public mail domains and wrong names', async () => {
    const team = await createTeam();
    for (const domain of ['gmail.com', 'GMail.com', 'example', 'a b.example'])
      expect(run(team.slug, domain).status).toBe(1);
    expect(run('no-such-team', newDomain()).status).toBe(1);
    expect(run(team.slug).status).toBe(1);
    expect(await prisma.teamDomain.count({ where: { teamId: team.id } })).toBe(
      0
    );
  });
});

it('has no SSO and no directory sync in the default settings', async () => {
  const names = ['AUTH_PROVIDERS', 'FEATURE_TEAM_DSYNC', 'FEATURE_TEAM_SSO'];
  const saved = names.map((name) => process.env[name]);
  names.forEach((name) => delete process.env[name]);
  try {
    jest.resetModules();
    const { default: settings } = await import('@/lib/env');
    expect(settings.authProviders).toEqual(['credentials']);
    expect(settings.teamFeatures).toMatchObject({ sso: false, dsync: false });
  } finally {
    names.forEach((name, index) => (process.env[name] = saved[index]));
  }
});
