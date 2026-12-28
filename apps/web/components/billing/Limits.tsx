import type { Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import { type FormEvent, useState } from 'react';
import useSWR from 'swr';
import { reloadCredits } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { textOf } from '@/lib/admin/request';
import { readLimits, saveLimit } from '@/lib/money/api';
import useTeamMembers from 'hooks/useTeamMembers';

const MOST = 1_000_000_000;

/** The owner sets how many credits a member can use in one month. */
export const Limits = ({ team }: { team: Team }) => {
  const { t, i18n } = useTranslation('common');
  const { members = [], isLoading } = useTeamMembers(team.slug);
  const { data, error, mutate } = useSWR(['credit-limits', team.id], () =>
    readLimits(team.id)
  );
  const [editing, setEditing] = useState<{ id: string; name: string } | null>(
    null
  );
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const limitOf = (id: string) =>
    data?.find(({ user_id }) => user_id === id)?.credits ?? null;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = String(
      new FormData(event.currentTarget).get('limit') ?? ''
    ).trim();
    if (text && (!/^\d+$/.test(text) || Number(text) > MOST)) {
      setProblem(t('limit-error'));
      return;
    }
    setBusy(true);
    setProblem('');
    try {
      await saveLimit(team.id, editing!.id, text ? Number(text) : null);
      await mutate();
      void reloadCredits(team.id);
      setEditing(null);
    } catch (failure) {
      setProblem(textOf(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">{t('limits')}</h2>
      <p className="text-mut">{t('limits-hint')}</p>
      <DataTable
        label={t('limits')}
        rows={members}
        rowKey={({ userId }) => userId}
        loading={isLoading || (!data && !error)}
        error={
          error && !data ? (
            <PageState kind="error" description={textOf(error)} />
          ) : undefined
        }
        columns={[
          {
            key: 'name',
            header: t('name'),
            wrap: true,
            cell: ({ user }) => user.name,
          },
          {
            key: 'limit',
            header: t('limit-month'),
            align: 'end',
            cell: ({ userId }) =>
              limitOf(userId)?.toLocaleString(i18n.language) ?? t('limit-none'),
          },
          {
            key: 'actions',
            header: t('export-actions'),
            cell: ({ userId, user }) => (
              <Button
                onClick={() => {
                  setProblem('');
                  setEditing({ id: userId, name: user.name });
                }}
              >
                {t('limit-change')}
                <span className="sr-only">{`: ${user.name}`}</span>
              </Button>
            ),
          },
        ]}
      />
      <Dialog
        open={editing !== null}
        onOpenChange={() => setEditing(null)}
        title={t('limit-title', { name: editing?.name })}
        closeLabel={t('close')}
      >
        <form onSubmit={submit} noValidate>
          <Field
            label={t('limit-month')}
            hint={t('limit-hint')}
            error={problem}
          >
            {(props) => (
              <Input
                {...props}
                name="limit"
                inputMode="numeric"
                defaultValue={editing ? (limitOf(editing.id) ?? '') : ''}
              />
            )}
          </Field>
          <div className="mt-5 flex justify-end gap-2">
            <Button onClick={() => setEditing(null)}>{t('cancel')}</Button>
            <Button type="submit" variant="primary" busy={busy}>
              {t('limit-save')}
            </Button>
          </div>
        </form>
      </Dialog>
    </section>
  );
};
