import type { DirectorySyncRequest } from '@boxyhq/saml-jackson';
import type { NextApiRequest, NextApiResponse } from 'next';
import { api } from '@/lib/api';
import { handleEvents } from '@/lib/dsync-events';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import jackson from '@/lib/jackson';
import { extractAuthToken } from '@/lib/server-common';

// Next.js reads only application/json. SCIM sends application/scim+json, which comes as text.
const parse = (body: unknown) => {
  if (typeof body !== 'string') return body;
  if (!body) return undefined;
  try {
    return JSON.parse(body);
  } catch {
    throw new ApiError(400, 'The body is not valid JSON.');
  }
};

const number = (value: unknown) =>
  typeof value === 'string' && value ? parseInt(value, 10) : undefined;

const handle = async (req: NextApiRequest, res: NextApiResponse) => {
  const { directorySync } = await jackson();
  const { count, startIndex, filter, directory } = req.query;
  const [directoryId, path, resourceId] = directory as string[];

  const request: DirectorySyncRequest = {
    method: req.method as string,
    body: parse(req.body),
    directoryId,
    resourceId,
    resourceType: path === 'Users' ? 'users' : 'groups',
    apiSecret: extractAuthToken(req),
    query: {
      count: number(count),
      startIndex: number(startIndex),
      filter: filter as string,
    },
  };

  // The library forgets a person before it tells us, so a deletion works only one time. This step
  // removes the person from the team first. If it fails, the directory can send the deletion again.
  if (req.method === 'DELETE' && path === 'Users' && resourceId) {
    const { status, data } = await directorySync.requests.handle(
      {
        ...request,
        method: 'PATCH',
        body: { Operations: [{ op: 'replace', value: { active: false } }] },
      },
      handleEvents
    );
    if (status !== 200) return res.status(status).json(data);
  }

  const { status, data } = await directorySync.requests.handle(
    request,
    handleEvents
  );
  res.status(status).json(data);
};

// The directory sends its own secret, so the origin does not matter.
export default api(
  { GET: handle, POST: handle, PUT: handle, PATCH: handle, DELETE: handle },
  { anyOrigin: true, enabled: () => env.teamFeatures.dsync }
);
