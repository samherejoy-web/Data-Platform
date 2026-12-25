import {
  ConfirmAction,
  SectionHeader,
  WithLoadingAndError,
} from '@/components/shared';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { toast } from '@/components/ui/toast';
import fetcher from '@/lib/fetcher';
import { send } from '@/lib/send';
import { ComputerDesktopIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import useSWR from 'swr';

type NextAuthSession = { id: string; expires: string; isCurrent: boolean };

const ManageSessions = () => {
  const { t } = useTranslation('common');
  const [removingAll, setRemovingAll] = useState(false);
  const [removing, setRemoving] = useState<NextAuthSession | null>(null);
  const { data, isLoading, error, mutate } = useSWR<{
    data: NextAuthSession[];
  }>('/api/sessions', fetcher);

  const remove = async () => {
    await send('DELETE', `/api/sessions/${removing!.id}`);
    toast.success(t('session-removed'));
    if (removing!.isCurrent) {
      window.location.reload();
    } else {
      await mutate();
    }
  };

  const removeAll = async () => {
    await send('DELETE', '/api/sessions');
    window.location.assign('/auth/login');
  };

  return (
    <WithLoadingAndError isLoading={isLoading} error={error}>
      <section className="space-y-4">
        <SectionHeader
          title={t('browser-sessions')}
          description={t('manage-sessions')}
          action={
            <Button variant="danger" onClick={() => setRemovingAll(true)}>
              {t('remove-all-sessions')}
            </Button>
          }
        />

        <DataTable
          label={t('browser-sessions')}
          rows={data?.data ?? []}
          rowKey={({ id }) => id}
          columns={[
            {
              key: 'device',
              header: t('device'),
              cell: ({ isCurrent }) => (
                <span className="flex items-center gap-2">
                  <ComputerDesktopIcon
                    className="size-5 shrink-0 text-mut"
                    aria-hidden="true"
                  />
                  {isCurrent ? t('this-browser') : t('other')}
                </span>
              ),
            },
            {
              key: 'actions',
              header: t('actions'),
              cell: (session) => (
                <Button variant="danger" onClick={() => setRemoving(session)}>
                  {t('remove')}
                </Button>
              ),
            },
          ]}
        />

        <ConfirmAction
          open={removingAll}
          onOpenChange={setRemovingAll}
          onConfirm={removeAll}
          title={t('remove-all-sessions')}
          description={t('remove-all-sessions-warning')}
          confirmLabel={t('remove')}
        />
        <ConfirmAction
          open={removing !== null}
          onOpenChange={() => setRemoving(null)}
          onConfirm={remove}
          title={t('remove-browser-session')}
          description={
            removing?.isCurrent
              ? t('remove-current-browser-session-warning')
              : t('remove-other-browser-session-warning')
          }
          confirmLabel={t('remove')}
        />
      </section>
    </WithLoadingAndError>
  );
};

export default ManageSessions;
