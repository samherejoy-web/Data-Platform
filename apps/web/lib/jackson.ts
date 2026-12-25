import jackson, { type JacksonOption } from '@boxyhq/saml-jackson';
import { isAuthProviderEnabled } from './auth';
import env from './env';
import { protectDefaultAgent } from './sso/public-url';

const quiet = () => undefined;

const opts = {
  externalUrl: env.appUrl,
  samlPath: env.jackson.sso.path,
  oidcPath: env.jackson.sso.oidcPath,
  samlAudience: env.appUrl,
  db: {
    engine: 'sql',
    type: 'postgres',
    url: env.databaseUrl,
  },
  idpDiscoveryPath: '/auth/sso/idp-select',
  // The sign-in can start at the identity provider only when this provider is on.
  idpEnabled: isAuthProviderEnabled('idp-initiated'),
  openid: {},
  // The messages of the library can hold emails and metadata.
  logger: {
    info: quiet,
    warn: quiet,
    error: () => console.error('sso library fault'),
  },
  // The traces hold profiles and tokens of people whose sign-in failed.
  ssoTraces: { disable: true },
  // Without this option, the library sends usage data to Mixpanel each day.
  noAnalytics: true,
} as JacksonOption;

const start = async () => {
  protectDefaultAgent();
  const { directorySyncController, ...rest } = await jackson(opts);
  return { ...rest, directorySync: directorySyncController };
};

const shared = global as { jackson?: ReturnType<typeof start> };

// One instance for the server. It has its own connections to the database.
export default function init() {
  shared.jackson ??= start().catch((error) => {
    shared.jackson = undefined;
    throw error;
  });
  return shared.jackson;
}
