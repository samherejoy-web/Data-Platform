import { type Caller, CoreError, callCore } from './client';

// The core service accepts only this name for the route. No user has it.
const TEAM: Caller = {
  userId: 'system:team',
  accountId: null,
  role: null,
  staff: null,
  mfa: false,
};

/**
 * Stops the assistants that this person connected to the team. Without a person, the team is gone,
 * so all its keys also stop. This throws if the core service did not do it.
 */
export const stopConnections = async (account: string, user?: string) => {
  const { response } = await callCore(TEAM, '/v1/connections/stop', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ account, user }),
  });
  if (!response.ok)
    throw new CoreError(
      502,
      'core_unavailable',
      'The service is not available. Try again.'
    );
};
