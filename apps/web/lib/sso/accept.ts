import { Role, type User } from '@prisma/client';
import type { Profile } from 'next-auth';
import { maxLengthPolicies } from '@/lib/common';
import { domainOf } from '@/lib/email/utils';
import env from '@/lib/env';
import { prisma } from '@/lib/prisma';

export const SSO_PROVIDER = 'boxyhq-saml';

// The answer of our route /api/oauth/userinfo.
export type TeamProfile = Profile & {
  id: string;
  email: string;
  firstName?: string;
  lastName?: string;
  roles?: string | string[];
  groups?: string | string[];
  requested: { tenant: string; connection: string };
};

// Two identity providers can use the same ID for different people.
export const externalId = ({ id, requested }: TeamProfile) =>
  [requested.tenant, requested.connection, id].join(':');

// The identity provider can make an admin, but never an owner.
const roleFor = (profile: TeamProfile, defaultRole: Role): Role => {
  const names = [profile.roles ?? profile.groups ?? []].flat().map((name) =>
    String(name)
      .replace(env.groupPrefix ?? '', '')
      .toUpperCase()
  );
  return names.includes(Role.ADMIN) || defaultRole === Role.ADMIN
    ? Role.ADMIN
    : Role.MEMBER;
};

// Returns the user, or null if this team cannot sign in the person.
// The team controls its identity provider, so each value of the profile can be false. Only the
// confirmed domain limits the emails that the team can use.
export const acceptTeamSignIn = (profile: TeamProfile): Promise<User | null> =>
  prisma.$transaction(async (tx) => {
    const { tenant, connection } = profile.requested ?? {};
    const email = String(profile.email).toLowerCase();
    const domain = domainOf(email);
    if (!tenant || !connection || !profile.id || !domain) {
      return null;
    }
    const confirmed = await tx.teamDomain.findFirst({
      where: { domain, teamId: tenant },
      include: { team: true },
    });
    if (!confirmed) {
      return null;
    }

    const providerAccountId = externalId(profile);
    const account = await tx.account.findUnique({
      where: {
        provider_providerAccountId: {
          provider: SSO_PROVIDER,
          providerAccountId,
        },
      },
      include: { user: true },
    });
    if (account) {
      return account.user.email === email ? account.user : null;
    }

    let user = await tx.user.findUnique({ where: { email } });
    if (!user) {
      const name = [profile.firstName, profile.lastName]
        .filter(Boolean)
        .join(' ');
      user = await tx.user.create({
        data: {
          name: (name || email).substring(0, maxLengthPolicies.name),
          email,
          emailVerified: new Date(),
        },
      });
    } else if (!user.emailVerified) {
      // Somebody made this account, but did not show that the address is theirs.
      await tx.session.deleteMany({ where: { userId: user.id } });
      await tx.account.deleteMany({ where: { userId: user.id } });
      user = await tx.user.update({
        where: { id: user.id },
        data: { password: null, emailVerified: new Date() },
      });
    }
    await tx.account.create({
      data: {
        userId: user.id,
        type: 'oauth',
        provider: SSO_PROVIDER,
        providerAccountId,
      },
    });
    // An existing member keeps the role.
    await tx.teamMember.createMany({
      data: {
        teamId: tenant,
        userId: user.id,
        role: roleFor(profile, confirmed.team.defaultRole),
      },
      skipDuplicates: true,
    });
    return user;
  });
