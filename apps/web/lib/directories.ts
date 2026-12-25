import env from './env';
import { ApiError } from './errors';
import jackson from './jackson';

type Result<T> = {
  data: T | null;
  error: { code: number; message: string } | null;
};

const product = env.jackson.productId;

const unwrap = <T>({ data, error }: Result<T>): T => {
  if (error) {
    throw new ApiError(
      error.code,
      error.code < 500 ? error.message : 'Something went wrong.'
    );
  }
  return data as T;
};

export const listDirectories = async (teamId: string) => {
  const { directorySync } = await jackson();
  return unwrap(
    await directorySync.directories.getByTenantAndProduct(teamId, product)
  );
};

export const createDirectory = async (
  teamId: string,
  { name, type }: { name: string; type: string }
) => {
  const { directorySync } = await jackson();
  return unwrap(
    await directorySync.directories.create({
      name,
      type: type as any,
      tenant: teamId,
      product,
    })
  );
};

export const getOwnDirectory = async (teamId: string, id: string) => {
  const { directorySync } = await jackson();
  const { data } = await directorySync.directories.get(id);
  if (data?.tenant !== teamId || data.product !== product) {
    throw new ApiError(404, 'Not found.');
  }
  return data;
};

export const updateDirectory = async (
  id: string,
  values: { name?: string; deactivated?: boolean }
) => {
  const { directorySync } = await jackson();
  return unwrap(await directorySync.directories.update(id, values));
};

export const deleteDirectory = async (id: string) => {
  const { directorySync } = await jackson();
  return unwrap(await directorySync.directories.delete(id));
};
