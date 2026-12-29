import type { OIDCSSORecord, SAMLSSORecord } from '@boxyhq/saml-jackson';
import { z } from 'zod';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { prisma } from '@/lib/prisma';
import { validateWithSchema } from '@/lib/zod';
import { checkPublicUrl, fetchPublic } from './public-url';

type Connection = SAMLSSORecord | OIDCSSORecord;

const product = env.jackson.productId;

// The form sends an empty value for each field that the person did not fill in.
const field = <T extends z.ZodType>(type: T) =>
  z.preprocess(
    (value) => (value === '' || value === null ? undefined : value),
    type.optional()
  );
const text = (max: number) => field(z.string().max(max));

const connectionSchema = z.object({
  name: text(100),
  description: text(100),
  rawMetadata: text(1_000_000),
  encodedRawMetadata: text(1_400_000),
  metadataUrl: text(2048),
  oidcDiscoveryUrl: text(2048),
  oidcMetadata: field(
    z.union([z.string().max(100_000), z.record(z.string(), z.unknown())])
  ),
  oidcClientId: text(1000),
  oidcClientSecret: text(1000),
  deactivated: field(z.boolean()),
  sortOrder: field(z.number().int()),
  forceAuthn: field(z.boolean()),
});

export const clientIdSchema = z.object({
  clientID: z.string().min(1).max(200),
});

const oidcMetadataSchema = z.object({
  issuer: z.string(),
  authorization_endpoint: z.string(),
  token_endpoint: z.string(),
  userinfo_endpoint: z.string(),
  jwks_uri: z.string(),
});

const parseJson = (value: string) => {
  try {
    return JSON.parse(value);
  } catch {
    throw new ApiError(422, 'The OIDC metadata is not valid JSON.');
  }
};

const readOidcMetadata = async (discoveryUrl?: string, given?: unknown) => {
  let metadata = typeof given === 'string' ? parseJson(given) : given;
  if (discoveryUrl) {
    const url = discoveryUrl.includes('/.well-known/')
      ? discoveryUrl
      : `${discoveryUrl.replace(/\/$/, '')}/.well-known/openid-configuration`;
    metadata = parseJson(await fetchPublic(url));
  }
  // Keeps only the known fields, so each address in the result is checked.
  const result = validateWithSchema(oidcMetadataSchema, metadata);
  await Promise.all(Object.values(result).map(checkPublicUrl));
  return result;
};

// Returns only the values that a team can set. The caller adds the team.
const readBody = async (body: unknown) => {
  const { metadataUrl, oidcDiscoveryUrl, oidcMetadata, ...values } =
    validateWithSchema(connectionSchema, body);
  const isOidc = Boolean(oidcDiscoveryUrl || oidcMetadata);
  return {
    isSaml: Boolean(
      metadataUrl || values.rawMetadata || values.encodedRawMetadata
    ),
    isOidc,
    values: {
      ...values,
      // The library follows redirects and checks less. So it gets the text, not the address.
      ...(metadataUrl && { rawMetadata: await fetchPublic(metadataUrl) }),
      ...(isOidc && {
        oidcMetadata: await readOidcMetadata(oidcDiscoveryUrl, oidcMetadata),
      }),
    },
  };
};

// The messages of the library for a wrong value help the person. Others stay hidden.
const call = async <T>(work: Promise<T>) => {
  try {
    return await work;
  } catch (error: any) {
    // The library gives this fault the status 500.
    if (error?.message === 'EntityID already exists for different tenant') {
      throw new ApiError(
        409,
        'A different team uses this identity provider. Ask our support team.',
        'provider_in_use'
      );
    }
    if (error?.name === 'JacksonError' && error.statusCode < 500) {
      throw new ApiError(error.statusCode, error.message);
    }
    throw error;
  }
};

export const listConnections = async (
  teamId: string
): Promise<Connection[]> => {
  const { apiController } = await jackson();
  return apiController.getConnections({ tenant: teamId, product });
};

export const getOwnConnection = async (
  teamId: string,
  clientID: string
): Promise<Connection> => {
  const { apiController } = await jackson();
  const [connection] = await apiController.getConnections({ clientID });
  if (connection?.tenant !== teamId || connection.product !== product) {
    throw new ApiError(404, 'Not found.');
  }
  return connection;
};

export const createConnection = async (teamId: string, body: unknown) => {
  if (!(await prisma.teamDomain.count({ where: { teamId } }))) {
    throw new ApiError(
      409,
      'Ask our support team to confirm your email domain first.',
      'no_confirmed_domain'
    );
  }
  const { isSaml, isOidc, values } = await readBody(body);
  if (isSaml === isOidc) {
    throw new ApiError(422, 'Give the metadata of your identity provider.');
  }
  const { apiController } = await jackson();
  const params: any = {
    ...values,
    tenant: teamId,
    product,
    redirectUrl: env.appUrl,
    defaultRedirectUrl: env.appUrl + env.jackson.sso.idpLoginPath,
  };
  return call<Connection>(
    isSaml
      ? apiController.createSAMLConnection(params)
      : apiController.createOIDCConnection(params)
  );
};

export const updateConnection = async (teamId: string, body: unknown) => {
  const { clientID } = validateWithSchema(clientIdSchema, body);
  const connection = await getOwnConnection(teamId, clientID);
  const { values } = await readBody(body);
  const { apiController } = await jackson();
  const params: any = {
    ...values,
    clientID,
    clientSecret: connection.clientSecret,
    tenant: teamId,
    product,
  };
  await call<unknown>(
    'idpMetadata' in connection
      ? apiController.updateSAMLConnection(params)
      : apiController.updateOIDCConnection(params)
  );
};

export const deleteConnection = async (teamId: string, clientID: string) => {
  const { clientSecret } = await getOwnConnection(teamId, clientID);
  const { apiController } = await jackson();
  await apiController.deleteConnections({ clientID, clientSecret });
};
