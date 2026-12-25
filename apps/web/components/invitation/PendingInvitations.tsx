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
import { roleName } from '@/lib/permissions';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import useInvitations from 'hooks/useInvitations';
import type { TeamInvitation } from 'models/invitation';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';

const PendingInvitations = ({ team }: { team: Team }) => {
  const [removing, setRemoving] = useState<TeamInvitation | null>(null);
  const { t } = useTranslation('common');
  const { isLoading, isError, invitations, mutateInvitation } = useInvitations({
    slug: team.slug,
    sentViaEmail: true,
  });

  if (isLoading) return <Loading />;
  if (isError) return <ErrorMessage message={isError.message} />;
  if (!invitations?.length) return null;

  const remove = async () => {
    const params = new URLSearchParams({ id: removing!.id });
    await send('DELETE', `/api/teams/${team.slug}/invitations?${params}`);
    await mutateInvitation();
    toast.success(t('invitation-deleted'));
  };

  return (
    <section className="space-y-4">
      <SectionHeader
        title={t('pending-invitations')}
        description={t('description-invitations')}
      />

      <DataTable
        label={t('pending-invitations')}
        rows={invitations}
        rowKey={({ id }) => id}
        columns={[
          {
            key: 'email',
            header: t('email'),
            cell: ({ email }) =>
              email && (
                <span className="flex items-center gap-2">
                  <LetterAvatar name={email} />
                  <span className="truncate">{email}</span>
                </span>
              ),
          },
          {
            key: 'role',
            header: t('role'),
            cell: ({ role }) => roleName(role),
          },
          {
            key: 'expires',
            header: t('expires-at'),
            cell: ({ expires }) => new Date(expires).toDateString(),
          },
          {
            key: 'actions',
            header: t('actions'),
            cell: (invitation) => (
              <Button variant="danger" onClick={() => setRemoving(invitation)}>
                {t('remove')}
                <span className="sr-only">: {invitation.email}</span>
              </Button>
            ),
          },
        ]}
      />

      <ConfirmAction
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        onConfirm={remove}
        title={t('confirm-delete-member-invitation')}
        description={t('delete-member-invitation-warning', {
          email: removing?.email,
        })}
        confirmLabel={t('delete')}
      />
    </section>
  );
};

export default PendingInvitations;
