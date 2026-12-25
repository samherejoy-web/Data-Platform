import { InviteMember } from '@/components/invitation';
import {
  ConfirmAction,
  Error as ErrorMessage,
  LetterAvatar,
  Loading,
  SectionHeader,
} from '@/components/shared';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { toast } from '@/components/ui/toast';
import { canChange } from '@/lib/rbac';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import useCanAccess from 'hooks/useCanAccess';
import useOwnRole from 'hooks/useOwnRole';
import useTeamMembers, { type TeamMemberWithUser } from 'hooks/useTeamMembers';
import { useSession } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import UpdateMemberRole from './UpdateMemberRole';

const Members = ({ team }: { team: Team }) => {
  const { data: session } = useSession();
  const { t } = useTranslation('common');
  const { canAccess } = useCanAccess();
  const own = useOwnRole(team.slug);
  const [inviting, setInviting] = useState(false);
  const [removing, setRemoving] = useState<TeamMemberWithUser | null>(null);

  const { isLoading, isError, members, mutateTeamMembers } = useTeamMembers(
    team.slug
  );

  if (isLoading) return <Loading />;
  if (isError) return <ErrorMessage message={isError.message} />;
  if (!members) return null;

  const remove = async () => {
    const params = new URLSearchParams({ memberId: removing!.userId });
    await send('DELETE', `/api/teams/${team.slug}/members?${params}`);
    await mutateTeamMembers();
    toast.success(t('member-deleted'));
  };

  // A person changes the own membership on the page with all teams.
  const isOpen = (member: TeamMemberWithUser) =>
    session?.user.id !== member.userId && !!own && canChange(own, member.role);
  const canUpdate = canAccess('team_member', ['update']);
  const canRemove = canAccess('team_member', ['delete']);

  return (
    <section className="space-y-4">
      <SectionHeader
        title={t('members')}
        description={t('members-description')}
        action={
          <Button variant="primary" onClick={() => setInviting(true)}>
            {t('add-member')}
          </Button>
        }
      />

      <DataTable
        label={t('members')}
        rows={members}
        rowKey={({ id }) => id}
        columns={[
          {
            wrap: true,
            key: 'name',
            header: t('name'),
            cell: ({ user }) => (
              <span className="flex items-center gap-2">
                <LetterAvatar name={user.name} />
                <span>{user.name}</span>
              </span>
            ),
          },
          {
            key: 'email',
            header: t('email'),
            cell: ({ user }) => user.email,
            wrap: true,
          },
          {
            key: 'role',
            header: t('role'),
            cell: (member) => (
              <UpdateMemberRole
                team={team}
                member={member}
                editable={isOpen(member) && canUpdate}
              />
            ),
          },
          ...(canRemove
            ? [
                {
                  key: 'actions',
                  header: t('actions'),
                  cell: (member: TeamMemberWithUser) =>
                    isOpen(member) && (
                      <Button onClick={() => setRemoving(member)}>
                        {t('remove')}
                        <span className="sr-only">: {member.user.name}</span>
                      </Button>
                    ),
                },
              ]
            : []),
        ]}
      />

      <ConfirmAction
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        onConfirm={remove}
        title={t('confirm-delete-member')}
        description={t('delete-member-warning', {
          name: removing?.user.name,
          email: removing?.user.email,
        })}
        confirmLabel={t('delete')}
      />
      <InviteMember visible={inviting} setVisible={setInviting} team={team} />
    </section>
  );
};

export default Members;
