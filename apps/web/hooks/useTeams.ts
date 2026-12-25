import fetcher from '@/lib/fetcher';
import useSWR, { mutate } from 'swr';
import type { ApiResponse, TeamWithMemberCount } from 'types';

const useTeams = () => {
  const url = `/api/teams`;

  const { data, error, isLoading } = useSWR<ApiResponse<TeamWithMemberCount[]>>(
    url,
    fetcher
  );

  // Ends when the new list is here.
  const mutateTeams = () => mutate(url);

  return {
    isLoading,
    isError: error,
    teams: data?.data,
    mutateTeams,
  };
};

export default useTeams;
