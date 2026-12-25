import type { NextAuthOptions } from 'next-auth';
import type { Provider } from 'next-auth/providers';
import BoxyHQSAMLProvider from 'next-auth/providers/boxyhq-saml';
import EmailProvider from 'next-auth/providers/email';
import GitHubProvider from 'next-auth/providers/github';
import GoogleProvider from 'next-auth/providers/google';
import { createUser, getUser } from 'models/user';
import { giveToOwner } from '@/lib/account';
import { isAuthProviderEnabled } from '@/lib/auth';
import { maxLengthPolicies } from '@/lib/common';
import { sendMagicLink } from '@/lib/email/sendMagicLink';
import { isEmailAllowed } from '@/lib/email/utils';
import env from '@/lib/env';
import { prisma } from '@/lib/prisma';
import { adapter } from '@/lib/session-adapter';
import {
  SSO_PROVIDER,
  type TeamProfile,
  acceptTeamSignIn,
  externalId,
} from '@/lib/sso/accept';

export const SESSION_MAX_AGE = 14 * 24 * 60 * 60; // 14 days
export const SECURE_COOKIE = env.appUrl.startsWith('https://');
export const SESSION_COOKIE =
  (SECURE_COOKIE ? '__Secure-' : '') + 'next-auth.session-token';

// The sign-in with a password is in pages/api/auth/login.ts, and the sign-in that starts at an
// identity provider is in pages/api/auth/idp-login.ts. NextAuth cannot make a database session
// for these two.
//
// Do not set allowDangerousEmailAccountLinking here. With it, a provider that sends the email of
// a different person can open the account of that person.
const providers: Provider[] = [];

if (isAuthProviderEnabled('github')) {
  providers.push(
    GitHubProvider({
      clientId: env.github.clientId,
      clientSecret: env.github.clientSecret,
    })
  );
}

if (isAuthProviderEnabled('google')) {
  providers.push(
    GoogleProvider({
      clientId: env.google.clientId,
      clientSecret: env.google.clientSecret,
    })
  );
}

if (isAuthProviderEnabled('saml')) {
  providers.push(
    BoxyHQSAMLProvider({
      authorization: { params: { scope: '' } },
      issuer: env.appUrl,
      clientId: 'dummy',
      clientSecret: 'dummy',
      profile: (profile) => ({
        id: externalId(profile as TeamProfile),
        email: profile.email,
        name: [profile.firstName, profile.lastName].filter(Boolean).join(' '),
        image: null,
      }),
      httpOptions: {
        timeout: 30000,
      },
    })
  );
}

if (isAuthProviderEnabled('email')) {
  providers.push(
    EmailProvider({
      server: {
        host: env.smtp.host,
        port: env.smtp.port,
        auth: {
          user: env.smtp.user,
          pass: env.smtp.password,
        },
      },
      from: env.smtp.from,
      maxAge: 1 * 60 * 60, // 1 hour
      // Does not wait, so the answer does not show if the account exists.
      sendVerificationRequest: async ({ identifier, url }) => {
        getUser({ email: identifier })
          .then((user) => user && sendMagicLink(identifier, url))
          .catch((error) => console.error('mail fault', error?.name));
      },
    })
  );
}

export const authOptions: NextAuthOptions = {
  adapter,
  providers,
  pages: {
    signIn: '/auth/login',
  },
  session: {
    strategy: 'database',
    maxAge: SESSION_MAX_AGE,
  },
  useSecureCookies: SECURE_COOKIE,
  secret: env.nextAuth.secret,
  // The details of an error can hold tokens and emails, so the log has only the code.
  logger: {
    error: (code) => console.error('next-auth fault', code),
    warn: (code) => console.warn('next-auth warning', code),
    debug: () => undefined,
  },
  callbacks: {
    async signIn({ user, account, profile, email }) {
      if (!user?.email || !account) {
        return false;
      }

      if (account.provider === SSO_PROVIDER) {
        return Boolean(
          profile && (await acceptTeamSignIn(profile as TeamProfile))
        );
      }

      const address = user.email.toLowerCase();
      if (!isEmailAllowed(address)) {
        return '/auth/login?error=allow-only-work-email';
      }

      const existingUser = await getUser({ email: address });

      if (account.provider === 'email') {
        if (email?.verificationRequest) return true;
        // The person opened the link.
        if (existingUser && !existingUser.emailVerified)
          await prisma.$transaction((tx) => giveToOwner(tx, address));
        return Boolean(existingUser);
      }

      // For an existing user without a link to this provider, NextAuth refuses the sign-in.
      if (!existingUser) {
        const newUser = await createUser({
          name: `${user.name}`,
          email: address,
        });
        await adapter.linkAccount!({
          providerAccountId: account.providerAccountId,
          userId: newUser.id,
          provider: account.provider,
          type: 'oauth',
        });
      }

      return true;
    },

    async session({ session, user }) {
      session.id = (user as unknown as { sessionId: string }).sessionId;
      session.user.id = user.id;
      session.user.name = user.name?.substring(0, maxLengthPolicies.name);
      return session;
    },
  },
};
