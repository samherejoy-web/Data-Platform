import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import useSWRInfinite from 'swr/infinite';
import { Balance, reloadCredits } from '@/components/credits/Balance';
import { PageTitle } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import useOwnRole from 'hooks/useOwnRole';
import { textOf } from '@/lib/admin/request';
import {
  type Export,
  type ExportStatus,
  type Receipt,
  cancelExport,
  isOpen,
  listExports,
  readReceipt,
  saveExport,
  saveReceipt,
} from '@/lib/money/api';

const PAGE = 25;
const POLL_MS = 2000;

const TONES = {
  running: 'neutral',
  waiting: 'warning',
  finishing: 'neutral',
  complete: 'success',
  cancelled: 'neutral',
  stopped: 'danger',
} as const;

const useTexts = () => {
  const { t } = useTranslation('common');
  const status: Record<ExportStatus, string> = {
    running: t('export-running'),
    waiting: t('export-waiting'),
    finishing: t('export-finishing'),
    complete: t('export-complete'),
    cancelled: t('export-cancelled'),
    stopped: t('export-stopped'),
  };
  // The reasons for a record that is not in the file, and for an export that stopped.
  const reasons: Record<string, string> = {
    undeliverable: t('reason-undeliverable'),
    unknown: t('reason-unknown'),
    catch_all: t('reason-catch-all'),
    empty: t('reason-empty'),
    removed: t('reason-removed'),
    duplicate: t('reason-duplicate'),
    cancelled: t('reason-cancelled'),
    daily_limit: t('reason-daily-limit'),
    approval_needed: t('reason-approval'),
    account_suspended: t('reason-suspended'),
    fields_changed: t('reason-fields'),
  };
  return {
    status,
    reasonOf: (code: string) => reasons[code] ?? t('reason-other'),
  };
};

const LeftOut = ({ counts }: { counts: Record<string, number> }) => {
  const { reasonOf } = useTexts();
  const { i18n } = useTranslation('common');
  return Object.entries(counts).map(([code, count]) => (
    <span key={code} className="block">
      {`${reasonOf(code)}: ${count.toLocaleString(i18n.language)}`}
    </span>
  ));
};

const ReceiptDialog = ({
  receipt,
  onClose,
}: {
  receipt: Receipt | null;
  onClose: () => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const show = (value: number) => value.toLocaleString(i18n.language);
  const time = (value: string) =>
    new Date(value).toLocaleString(i18n.language, { timeZoneName: 'short' });
  const rows: [string, React.ReactNode][] = receipt
    ? [
        [t('receipt-number'), receipt.id],
        [t('receipt-ordered'), time(receipt.ordered_at)],
        [t('receipt-finished'), time(receipt.finished_at)],
        [t('receipt-records'), show(receipt.records)],
        [t('export-delivered'), show(receipt.delivered)],
        [t('credits'), show(receipt.credits)],
        ...(Object.keys(receipt.left_out).length
          ? ([
              [
                t('export-left-out'),
                <LeftOut key="left-out" counts={receipt.left_out} />,
              ],
            ] as [string, React.ReactNode][])
          : []),
        [
          t('receipt-columns'),
          receipt.columns.map(({ label }) => label).join(', '),
        ],
        ...(receipt.file
          ? ([['SHA-256', receipt.file.sha256]] as [string, string][])
          : []),
      ]
    : [];
  return (
    <Dialog
      open={receipt !== null}
      onOpenChange={(open) => !open && onClose()}
      title={t('receipt')}
      closeLabel={t('close')}
      footer={
        receipt && (
          <Button onClick={() => saveReceipt(receipt)}>
            {t('receipt-save')}
          </Button>
        )
      }
    >
      <dl className="grid gap-3">
        {rows.map(([name, value]) => (
          <div key={name}>
            <dt className="text-sm text-mut">{name}</dt>
            <dd className="tabular-nums [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
    </Dialog>
  );
};

/** The exports of a team, with their progress. */
export const Exports = ({ teamId, slug }: { teamId: string; slug: string }) => {
  const role = useOwnRole(slug);
  // The billing role reads the list and the receipts, but it gets no contacts.
  const canUse = role !== undefined && role !== 'BILLING';
  const { t, i18n } = useTranslation('common');
  const { status: statusText, reasonOf } = useTexts();
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [cancelling, setCancelling] = useState<Export | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const { data, error, size, setSize, isLoading, mutate } = useSWRInfinite(
    (index: number, last: Export[] | null) =>
      last && last.length < PAGE
        ? null
        : ['exports', teamId, index ? last?.[last.length - 1].id : undefined],
    ([, team, before]) => listExports(team, before),
    {
      refreshInterval: (pages) => (pages?.flat().some(isOpen) ? POLL_MS : 0),
      onSuccess: () => void reloadCredits(teamId),
      revalidateAll: true,
    }
  );
  const rows = data?.flat() ?? [];
  const show = (value: number) => value.toLocaleString(i18n.language);
  const day = (value: string) =>
    new Date(value).toLocaleString(i18n.language, {
      dateStyle: 'medium',
      timeStyle: 'short',
    });

  const attempt = async (work: () => Promise<unknown>) => {
    try {
      await work();
    } catch (problem) {
      toast.error(textOf(problem));
    }
  };

  return (
    <div className="grid min-w-0 gap-4">
      <PageTitle title={t('exports')} />
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">{t('exports')}</h1>
        <Balance teamId={teamId} />
      </div>
      <DataTable
        label={t('exports')}
        rows={rows}
        rowKey={({ id }) => id}
        loading={isLoading}
        loadingLabel={t('search-loading')}
        error={
          error &&
          !data && (
            <PageState
              kind="error"
              title={t('exports-failed')}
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
            title={t('exports-empty')}
            description={t('exports-empty-hint')}
          />
        }
        columns={[
          {
            key: 'created_at',
            header: t('export-date'),
            cell: ({ created_at }) => day(created_at),
          },
          {
            key: 'status',
            header: t('export-status'),
            wrap: true,
            cell: (row) => (
              <span className="grid gap-1">
                <span>
                  <Badge tone={TONES[row.status]}>
                    {statusText[row.status]}
                  </Badge>
                </span>
                {row.fault && (
                  <span className="text-[13px] text-mut">
                    {reasonOf(row.fault)}
                  </span>
                )}
                {row.status === 'waiting' && row.wake_at && (
                  <span className="text-[13px] text-mut">
                    {t('export-continues', { time: day(row.wake_at) })}
                  </span>
                )}
              </span>
            ),
          },
          {
            key: 'delivered',
            header: t('export-delivered'),
            align: 'end',
            cell: (row) =>
              t('export-progress', {
                done: show(row.delivered),
                total: show(row.total),
              }),
          },
          {
            key: 'left_out',
            header: t('export-left-out'),
            wrap: true,
            cell: ({ left_out }) =>
              Object.keys(left_out).length ? (
                <LeftOut counts={left_out} />
              ) : (
                '–'
              ),
          },
          {
            key: 'charged',
            header: t('credits'),
            align: 'end',
            cell: ({ charged }) => show(charged),
          },
          {
            key: 'actions',
            header: t('export-actions'),
            cell: (row) => (
              <span className="flex gap-2 py-1">
                {canUse && row.file_until && (
                  <Button
                    busy={saving === row.id}
                    onClick={async () => {
                      setSaving(row.id);
                      await attempt(() => saveExport(teamId, row.id));
                      setSaving(null);
                    }}
                  >
                    {t('export-download')}
                    <span className="sr-only">{`: ${day(row.created_at)}`}</span>
                  </Button>
                )}
                {isOpen(row) ? (
                  canUse &&
                  row.status !== 'finishing' && (
                    <Button onClick={() => setCancelling(row)}>
                      {t('export-stop')}
                      <span className="sr-only">
                        {`: ${day(row.created_at)}`}
                      </span>
                    </Button>
                  )
                ) : (
                  <Button
                    variant="ghost"
                    onClick={() =>
                      void attempt(async () =>
                        setReceipt(await readReceipt(teamId, row.id))
                      )
                    }
                  >
                    {t('receipt')}
                    <span className="sr-only">{`: ${day(row.created_at)}`}</span>
                  </Button>
                )}
              </span>
            ),
          },
        ]}
      />
      <p className="text-mut">{t('export-file-days')}</p>
      {data && data[data.length - 1].length === PAGE && (
        <Button
          className="justify-self-start"
          onClick={() => void setSize(size + 1)}
        >
          {t('show-more')}
        </Button>
      )}
      <ReceiptDialog receipt={receipt} onClose={() => setReceipt(null)} />
      <ConfirmDialog
        open={cancelling !== null}
        onOpenChange={() => setCancelling(null)}
        title={t('export-stop-title')}
        description={t('export-stop-text')}
        confirmLabel={t('export-stop')}
        cancelLabel={t('export-continue')}
        errorText={t('export-stop-failed')}
        onConfirm={async () => {
          await cancelExport(teamId, cancelling!.id);
          await mutate();
        }}
      />
    </div>
  );
};
