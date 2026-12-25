import { useSession } from 'next-auth/react';
import { availableRoles } from '@/lib/permissions';
import { canGive } from '@/lib/rbac';
import useTeamMembers from './useTeamMembers';

/** The roles that the user can give to other members of this team. */
const useGivableRoles = (slug: string) => {
  const { data } = useSession();
  const { members } = useTeamMembers(slug);
  const own = members?.find(({ userId }) => userId === data?.user.id)?.role;
  return availableRoles.filter(({ id }) => own && canGive(own, id));
};

export default useGivableRoles;
