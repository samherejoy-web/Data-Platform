import type { ZodType, z } from 'zod';
import { ApiError } from '../errors';

export * from './schema';

export const validateWithSchema = <ZSchema extends ZodType>(
  schema: ZSchema,
  data: unknown
) => {
  const result = schema.safeParse(data);

  if (!result.success) {
    const { issues } = result.error;
    const fields: Record<string, string> = {};
    for (const { path, message } of issues) {
      if (path.length) fields[String(path[0])] ??= message;
    }
    throw new ApiError(422, issues[0].message, undefined, fields);
  }

  return result.data as z.infer<ZSchema>;
};
