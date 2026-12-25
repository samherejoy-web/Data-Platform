import {
  ConfirmAction,
  LetterAvatar,
  PageTitle,
  SectionHeader,
  WithLoadingAndError,
} from '@/components/shared';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import useTeams from 'hooks/useTeams';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import { useRouter } from 'next/router';
import { useEffect, useState } from 'react';
import type { TeamWithMemberCount } from 'types';
import CreateTeam from './CreateTeam';

const Teams = () => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { isLoading, isError, teams, mutateTeams } = useTeams();
  const [leaving, setLeaving] = useState<TeamWithMemberCount | null>(null);
  const [creating, setCreating] = useState(false);
  const { newTeam } = router.query;

  useEffect(() => {
    if (newTeam) setCreating(true);
  }, [newTeam]);

  const leave = async () => {
    await send('PUT', `/api/teams/${leaving!.slug}/members`);
    await mutateTeams();
    toast.success(t('leave-team-success'));
  };

  return (
    <WithLoadingAndError isLoading={isLoading} error={isError}>
      <PageTitle title={t('all-teams')} />
      <div className="space-y-4">
        <SectionHeader
          level="h1"
          title={t('all-teams')}
          description={t('team-listed')}
          action={
            <Button variant="primary" onClick={() => setCreating(true)}>
              {t('create-team')}
            </Button>
          }
        />

        <DataTable
          label={t('all-teams')}
          rows={teams ?? []}
          rowKey={({ id }) => id}
          empty={
            <PageState
              kind="empty"
              title={t('no-teams-title')}
              description={t('no-teams-description')}
            />
          }
          columns={[
            {
              key: 'name',
              header: t('name'),
              cell: ({ name, slug }) => (
                <Link
                  href={`/teams/${slug}/members`}
                  className="flex items-center gap-2 !-outline-offset-2"
                >
                  <LetterAvatar name={name} />
                  <span className="truncate underline underline-offset-[3px]">
                    {name}
                  </span>
                </Link>
              ),
            },
            {
              key: 'members',
              header: t('members'),
              cell: ({ _count }) => _count.members,
              align: 'end',
            },
            {
              key: 'createdAt',
              header: t('created-at'),
              cell: ({ createdAt }) => new Date(createdAt).toDateString(),
            },
            {
              key: 'actions',
              header: t('actions'),
              cell: (team) => (
                <Button variant="danger" onClick={() => setLeaving(team)}>
                  {t('leave-team')}
                  <span className="sr-only">: {team.name}</span>
                </Button>
              ),
            },
          ]}
        />

        <ConfirmAction
          open={leaving !== null}
          onOpenChange={() => setLeaving(null)}
          onConfirm={leave}
          title={`${t('leave-team')} ${leaving?.name}`}
          description={t('leave-team-confirmation')}
          confirmLabel={t('leave-team')}
        />
        <CreateTeam visible={creating} setVisible={setCreating} />
      </div>
    </WithLoadingAndError>
  );
};

export default Teams;
