import type { Team } from '@prisma/client';
import useOwnRole from 'hooks/useOwnRole';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import useSWR from 'swr';
import { ConfirmAction, SectionHeader } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { textOf } from '@/lib/admin/request';
import {
  type ApiKey,
  listCalls,
  listKeys,
  removeKey,
  resumeKey,
} from '@/lib/apiKeys';
import { ConnectAssistant } from './ConnectAssistant';
import { LimitDialog, NewAPIKey, useScopeNames } from './NewAPIKey';

const Calls = ({ teamId, apiKey }: { teamId: string; apiKey: ApiKey }) => {
  const { t, i18n } = useTranslation('common');
  const { data, error, isLoading } = useSWR(
    ['api-calls', teamId, apiKey.id],
    () => listCalls(teamId, apiKey.id)
  );
  return (
    <DataTable
      label={t('api-calls')}
      rows={data ?? []}
      rowKey={({ id }) => id}
      loading={isLoading}
      error={error && textOf(error)}
      empty={t('api-calls-none')}
      columns={[
        {
          key: 'at',
          header: t('api-call-time'),
          cell: ({ at }) =>
            new Date(at).toLocaleString(i18n.language, {
              dateStyle: 'short',
              timeStyle: 'medium',
            }),
        },
        {
          key: 'action',
          header: t('api-call-action'),
          cell: ({ action }) => action.replaceAll('_', ' '),
        },
        { key: 'records', header: t('api-call-records'), align: 'end' },
        { key: 'credits', header: t('credits'), align: 'end' },
        {
          key: 'status',
          header: t('status'),
          align: 'end',
          cell: ({ status }) => status ?? '–',
        },
      ]}
    />
  );
};

const APIKeys = ({ team, mcpAddress }: { team: Team; mcpAddress: string }) => {
  const { t, i18n } = useTranslation('common');
  const scopeNames = useScopeNames();
  const isOwner = useOwnRole(team.slug) === 'OWNER';
  const { data, error, isLoading, mutate } = useSWR(['api-keys', team.id], () =>
    listKeys(team.id)
  );
  const [removing, setRemoving] = useState<ApiKey | null>(null);
  const [limiting, setLimiting] = useState<ApiKey | null>(null);
  const [watching, setWatching] = useState<ApiKey | null>(null);
  const [creating, setCreating] = useState(false);
  const day = (value: string | null) =>
    value
      ? new Date(value).toLocaleDateString(i18n.language, {
          dateStyle: 'medium',
        })
      : t('api-key-never');

  const resume = async (key: ApiKey) => {
    try {
      await resumeKey(team.id, key.id);
      await mutate();
    } catch (problem) {
      toast.error(textOf(problem));
    }
  };

  return (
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
        rows={data ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        loadingLabel={t('search-loading')}
        error={
          error &&
          !data && (
            <PageState
              kind="error"
              description={textOf(error)}
              action={
                <Button onClick={() => void mutate()}>
                  {t('search-retry')}
                </Button>
              }
            />
          )
        }
        empty={
          <PageState
            kind="empty"
            title={t('no-api-key-title')}
            description={t('api-key-description')}
          />
        }
        columns={[
          {
            key: 'name',
            header: t('name'),
            wrap: true,
            cell: ({ name, start, connection }) => (
              <span className="grid">
                {name}
                <span className="text-[13px] text-mut">
                  {connection ? t('api-key-connection') : `${start}…`}
                </span>
              </span>
            ),
          },
          {
            key: 'status',
            header: t('status'),
            wrap: true,
            cell: (key) =>
              key.suspended_at ? (
                <span className="grid gap-1">
                  <span>
                    <Badge tone="danger">{t('api-key-suspended')}</Badge>
                  </span>
                  <span className="text-[13px] text-mut">
                    {t('api-key-suspended-hint')}
                  </span>
                </span>
              ) : key.ends_at && new Date(key.ends_at) < new Date() ? (
                <Badge tone="neutral">{t('api-key-ended')}</Badge>
              ) : (
                <Badge tone="success">{t('active')}</Badge>
              ),
          },
          {
            key: 'scopes',
            header: t('api-key-scopes'),
            wrap: true,
            cell: ({ scopes }) =>
              scopes.map((scope) => scopeNames[scope]).join(', '),
          },
          {
            key: 'daily_credits',
            header: t('api-key-credits'),
            align: 'end',
            cell: ({ daily_credits }) =>
              daily_credits
                ? daily_credits.toLocaleString(i18n.language)
                : t('api-key-no-credits'),
          },
          {
            key: 'last_used_at',
            header: t('api-key-used'),
            cell: ({ last_used_at }) => day(last_used_at),
          },
          {
            key: 'ends_at',
            header: t('api-key-ends'),
            cell: ({ ends_at }) => day(ends_at),
          },
          {
            key: 'actions',
            header: t('actions'),
            cell: (key) => {
              const of = <span className="sr-only">: {key.name}</span>;
              return (
                <span className="flex gap-2 py-1">
                  {key.suspended_at && (
                    <Button onClick={() => void resume(key)}>
                      {t('api-key-resume')}
                      {of}
                    </Button>
                  )}
                  {isOwner && (
                    <Button onClick={() => setLimiting(key)}>
                      {t('api-key-limit')}
                      {of}
                    </Button>
                  )}
                  <Button variant="ghost" onClick={() => setWatching(key)}>
                    {t('api-calls')}
                    {of}
                  </Button>
                  <Button variant="ghost" onClick={() => setRemoving(key)}>
                    {t('revoke')}
                    {of}
                  </Button>
                </span>
              );
            },
          },
        ]}
      />
      <p className="text-mut">
        {t('api-key-help')}{' '}
        <a href="/api/v1/openapi.json" className="ui-link">
          {t('api-document')}
        </a>
      </p>
      <ConnectAssistant address={mcpAddress} />
      <ConfirmAction
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        onConfirm={async () => {
          await removeKey(team.id, removing!.id);
          await mutate();
          toast.success(
            removing!.connection
              ? t('connection-removed')
              : t('api-key-deleted')
          );
        }}
        title={
          removing?.connection ? t('connection-remove') : t('revoke-api-key')
        }
        description={
          removing?.connection
            ? t('connection-remove-confirm')
            : t('revoke-api-key-confirm')
        }
        confirmLabel={
          removing?.connection ? t('connection-remove') : t('revoke-api-key')
        }
      />
      <Dialog
        open={watching !== null}
        onOpenChange={() => setWatching(null)}
        title={watching ? t('api-calls-of', { name: watching.name }) : ''}
        placement="end"
        closeLabel={t('close')}
      >
        {watching && <Calls teamId={team.id} apiKey={watching} />}
      </Dialog>
      <LimitDialog
        teamId={team.id}
        apiKey={limiting}
        onClose={() => setLimiting(null)}
        onSaved={() => mutate()}
      />
      <NewAPIKey
        teamId={team.id}
        isOwner={isOwner}
        open={creating}
        onClose={() => setCreating(false)}
        onCreated={() => void mutate()}
      />
    </section>
  );
};

export default APIKeys;
