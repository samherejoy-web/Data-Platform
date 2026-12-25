import { Select } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { roleName } from '@/lib/permissions';
import { send } from '@/lib/send';
import type { Role, Team } from '@prisma/client';
import useGivableRoles from 'hooks/useGivableRoles';
import useTeamMembers, { type TeamMemberWithUser } from 'hooks/useTeamMembers';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';

/** The role of a member. It is a list if the user can change it. */
const UpdateMemberRole = ({
  team,
  member,
  editable,
}: {
  team: Team;
  member: TeamMemberWithUser;
  editable: boolean;
}) => {
  const { t } = useTranslation('common');
  const { mutateTeamMembers } = useTeamMembers(team.slug);
  const roles = useGivableRoles(team.slug);
  // The new role, until the server has an answer. After a refusal, the list goes back.
  const [chosen, setChosen] = useState<Role | null>(null);

  if (!editable) {
    return <>{roleName(member.role)}</>;
  }

  const update = async (role: Role) => {
    setChosen(role);
    try {
      await send('PATCH', `/api/teams/${team.slug}/members`, {
        memberId: member.userId,
        role,
      });
      await mutateTeamMembers();
      toast.success(t('member-role-updated'));
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setChosen(null);
    }
  };

  return (
    <Select
      aria-label={`${t('role')}: ${member.user.name}`}
      value={chosen ?? member.role}
      // A disabled list loses the focus, so a second change just does nothing.
      aria-busy={chosen !== null}
      onChange={(event) => chosen || update(event.target.value as Role)}
      className="min-w-28"
    >
      {/* The user can take this role away, but cannot give it back. */}
      {!roles.some(({ id }) => id === member.role) && (
        <option value={member.role} disabled>
          {roleName(member.role)}
        </option>
      )}
      {roles.map(({ id, name }) => (
        <option value={id} key={id}>
          {name}
        </option>
      ))}
    </Select>
  );
};

export default UpdateMemberRole;
