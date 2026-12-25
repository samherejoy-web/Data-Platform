import { Prisma } from '@prisma/client';
import type { NextApiRequest, NextApiResponse } from 'next';
import { hasGoodOrigin } from './core/origin';
import { sendError } from './core/path';
import { ApiError } from './errors';

type Handler = (req: NextApiRequest, res: NextApiResponse) => unknown;

type Options = {
  // For routes that other servers or an identity provider call.
  anyOrigin?: boolean;
  // The route gives 404 when this returns false. This check is the first one.
  enabled?: (req: NextApiRequest) => boolean | Promise<boolean>;
};

const toApiError = (error: unknown) => {
  if (error instanceof ApiError) return error;
  if (error instanceof Prisma.PrismaClientKnownRequestError) {
    if (error.code === 'P2025') return new ApiError(404, 'Not found.');
    if (error.code === 'P2002')
      return new ApiError(409, 'This exists already.');
  }
  // An error of the SSO library. Its message can hold details of the provider.
  const { name, statusCode } = (error ?? {}) as {
    name?: string;
    statusCode?: number;
  };
  if (name === 'JacksonError' && statusCode && statusCode < 500) {
    return new ApiError(statusCode, 'The sign-in is not valid. Start again.');
  }
  return new ApiError(500, 'Something went wrong.');
};

export const sendApiError = (res: NextApiResponse, error: unknown) => {
  const { status, code, message, fields } = toApiError(error);
  // The message of an unexpected error can hold personal data, so the log has only its name.
  if (status >= 500) console.error('api fault', (error as Error)?.name, status);
  sendError(res, status, code, message, fields);
};

// Makes a route from one function for each method. It checks the origin and sends the errors.
export const api =
  (methods: Record<string, Handler>, options: Options = {}) =>
  async (req: NextApiRequest, res: NextApiResponse) => {
    try {
      if (options.enabled && !(await options.enabled(req))) {
        throw new ApiError(404, 'Not found.');
      }
      const handle = methods[req.method ?? ''];
      if (!handle) {
        res.setHeader('Allow', Object.keys(methods).join(', '));
        throw new ApiError(405, 'This method is not valid.');
      }
      if (!options.anyOrigin && !hasGoodOrigin(req)) {
        throw new ApiError(
          403,
          'This request is not from our site.',
          'bad_origin'
        );
      }
      await handle(req, res);
    } catch (error) {
      sendApiError(res, error);
    }
  };

// Starts work that must not change the time of the answer. Send the answer first.
export const afterReply = (work: () => Promise<unknown>) => {
  work().catch((error) => console.error('background fault', error?.name));
};
