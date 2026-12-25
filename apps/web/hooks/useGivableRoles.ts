import { availableRoles } from '@/lib/permissions';
import { canGive } from '@/lib/rbac';
import useOwnRole from './useOwnRole';

/** The roles that the user can give to other members of this team. */
const useGivableRoles = (slug: string) => {
  const own = useOwnRole(slug);
  return availableRoles.filter(({ id }) => own && canGive(own, id));
};

export default useGivableRoles;
