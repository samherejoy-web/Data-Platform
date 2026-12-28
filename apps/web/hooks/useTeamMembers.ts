import fetcher from '@/lib/fetcher';
import type { TeamMember, User } from '@prisma/client';
import useSWR, { mutate } from 'swr';
import type { ApiResponse } from 'types';

export type TeamMemberWithUser = TeamMember & { user: User };

const useTeamMembers = (slug: string) => {
  const url = `/api/teams/${slug}/members`;

  const { data, error, isLoading } = useSWR<ApiResponse<TeamMemberWithUser[]>>(
    url,
    fetcher
  );

  // Ends when the new list is here. The own role can also be new.
  const mutateTeamMembers = () =>
    Promise.all([mutate(url), mutate(`/api/teams/${slug}/permissions`)]);

  return {
    isLoading,
    isError: error,
    members: data?.data,
    mutateTeamMembers,
  };
};

export default useTeamMembers;
