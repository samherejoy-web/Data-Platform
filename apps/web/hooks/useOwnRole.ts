import { useSession } from 'next-auth/react';
import useTeamMembers from './useTeamMembers';

/** The role of the user in this team. It is undefined while the list loads. */
const useOwnRole = (slug: string) => {
  const { data } = useSession();
  const { members } = useTeamMembers(slug);
  return members?.find(({ userId }) => userId === data?.user.id)?.role;
};

export default useOwnRole;
