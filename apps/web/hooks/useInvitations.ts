import useSWR, { mutate } from 'swr';

import fetcher from '@/lib/fetcher';
import type { ApiResponse } from 'types';
import { TeamInvitation } from 'models/invitation';

interface Props {
  slug: string;
  sentViaEmail: boolean;
}

const useInvitations = ({ slug, sentViaEmail }: Props) => {
  const url = `/api/teams/${slug}/invitations?sentViaEmail=${sentViaEmail}`;

  const { data, error, isLoading } = useSWR<ApiResponse<TeamInvitation[]>>(
    url,
    fetcher
  );

  // Ends when the new list is here.
  const mutateInvitation = () => mutate(url);

  return {
    isLoading,
    isError: error,
    invitations: data?.data,
    mutateInvitation,
  };
};

export default useInvitations;
