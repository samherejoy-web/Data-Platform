import type { Role } from '@prisma/client';
import useSWR from 'swr';
import fetcher from '@/lib/fetcher';
import type { Permission } from '@/lib/permissions';

/**
 * The role of the user in this team. It is undefined while it loads. Only some roles can read the
 * list of the members, so it does not come from there.
 */
const useOwnRole = (slug: string) =>
  useSWR<{ data: Permission[]; role: Role }>(
    `/api/teams/${slug}/permissions`,
    fetcher
  ).data?.role;

export default useOwnRole;
