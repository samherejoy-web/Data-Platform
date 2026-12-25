import { createDecipheriv } from 'node:crypto';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import type { TeamProfile } from './accept';

type Sealed = { value: string; iv: string; tag: string };

const open = ({ value, iv, tag }: Sealed, key: string) => {
  const decipher = createDecipheriv(
    'aes-256-gcm',
    Buffer.from(key, 'hex'),
    Buffer.from(iv, 'base64')
  );
  decipher.setAuthTag(Buffer.from(tag, 'base64'));
  return JSON.parse(
    decipher.update(value, 'base64', 'utf8') + decipher.final('utf8')
  );
};

// Returns the profile for an access token of the SSO library.
//
// The library repeats the tenant that the browser typed in the address. A person can start the
// sign-in with the tenant of a different team and their own connection. So this function reads
// the connection from the record of the token, and the team from the connection.
export const readProfile = async (token: string): Promise<TeamProfile> => {
  const { oauthController, apiController } = await jackson();
  const profile = await oauthController.userInfo(token);
  const [key, id] = token.split('.');
  const { clientID } = open(
    await (oauthController as any).tokenStore.get(id),
    key
  );
  const [connection] = clientID
    ? await apiController.getConnections({ clientID })
    : [];
  if (!connection || connection.product !== env.jackson.productId) {
    throw new ApiError(401, 'This sign-in is not valid.');
  }
  const { email, firstName, lastName, roles, groups } = profile;
  return {
    id: profile.id,
    email,
    firstName,
    lastName,
    roles,
    groups,
    requested: { tenant: connection.tenant, connection: clientID },
  };
};
