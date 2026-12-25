import {
  ConfirmAction,
  SectionHeader,
  WithLoadingAndError,
} from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import type { ApiKey, Team } from '@prisma/client';
import useAPIKeys from 'hooks/useAPIKeys';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import NewAPIKey from './NewAPIKey';

const APIKeys = ({ team }: { team: Team }) => {
  const { t } = useTranslation('common');
  const { data, isLoading, error, mutate } = useAPIKeys(team.slug);
  const [revoking, setRevoking] = useState<ApiKey | null>(null);
  const [creating, setCreating] = useState(false);

  const revoke = async () => {
    await send('DELETE', `/api/teams/${team.slug}/api-keys/${revoking!.id}`);
    await mutate();
    toast.success(t('api-key-deleted'));
  };

  return (
    <WithLoadingAndError isLoading={isLoading} error={error}>
      <section className="space-y-4">
        <SectionHeader
          title={t('api-keys')}
          description={t('api-keys-description')}
          action={
            <Button variant="primary" onClick={() => setCreating(true)}>
              {t('create-api-key')}
            </Button>
          }
        />
        <DataTable
          label={t('api-keys')}
          rows={data?.data ?? []}
          rowKey={({ id }) => id}
          empty={
            <PageState
              kind="empty"
              title={t('no-api-key-title')}
              description={t('api-key-description')}
            />
          }
          columns={[
            { key: 'name', header: t('name') },
            {
              key: 'status',
              header: t('status'),
              cell: () => <Badge tone="success">{t('active')}</Badge>,
            },
            {
              key: 'createdAt',
              header: t('created'),
              cell: ({ createdAt }) => new Date(createdAt).toLocaleDateString(),
            },
            {
              key: 'actions',
              header: t('actions'),
              cell: (apiKey) => (
                <Button variant="danger" onClick={() => setRevoking(apiKey)}>
                  {t('revoke')}
                  <span className="sr-only">: {apiKey.name}</span>
                </Button>
              ),
            },
          ]}
        />
        <ConfirmAction
          open={revoking !== null}
          onOpenChange={() => setRevoking(null)}
          onConfirm={revoke}
          title={t('revoke-api-key')}
          description={t('revoke-api-key-confirm')}
          confirmLabel={t('revoke-api-key')}
        />
        <NewAPIKey
          team={team}
          visible={creating}
          setVisible={setCreating}
          onCreated={mutate}
        />
      </section>
    </WithLoadingAndError>
  );
};

export default APIKeys;
