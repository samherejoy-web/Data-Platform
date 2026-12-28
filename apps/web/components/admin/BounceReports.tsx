/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { toast } from '@/components/ui/toast';
import { useCore, useStaffData } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import { core } from '@/lib/admin/request';
import { LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';

type Report = {
  id: string;
  account_id: string;
  created_at: string;
  hold: 'new_account' | 'many_bounces';
  waiting: number;
  credits: number;
};

const HOLDS = {
  new_account: 'The account is less than 7 days old.',
  many_bounces: 'More than 25 percent of its addresses bounced in 30 days.',
};

/** The bounce reports that need a decision. The customer waits for the credits. */
export const BounceReports = () => {
  const { data, error, mutate } = useCore<Report[]>('/bounces');
  const rows = data ?? [];
  const ids = Array.from(new Set(rows.map(({ account_id }) => account_id)));
  const { data: teams = [] } = useStaffData<{ id: string; name: string }[]>(
    ids.length ? `/accounts?id=${encodeURIComponent(ids.join())}` : null
  );
  const teamOf = (id: string) =>
    teams.find((team) => team.id === id)?.name ?? id;
  const [deciding, setDeciding] = useState<{
    report: Report;
    approve: boolean;
  } | null>(null);
  const approve = deciding?.approve;

  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Bounce reports that wait</h2>
      <DataTable
        label="Bounce reports"
        rows={rows}
        rowKey={({ id }) => id}
        loading={!data && !error}
        empty="No report waits"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          {
            key: 'account_id',
            header: 'Customer',
            wrap: true,
            cell: ({ account_id }) => teamOf(account_id),
          },
          {
            key: 'hold',
            header: 'Why it waits',
            wrap: true,
            cell: ({ hold }) => HOLDS[hold],
          },
          {
            key: 'waiting',
            header: 'Addresses',
            align: 'end',
            cell: ({ waiting }) => showNumber(waiting),
          },
          {
            key: 'credits',
            header: 'Credits',
            align: 'end',
            cell: ({ credits }) => showNumber(credits),
          },
          {
            key: 'created_at',
            header: 'Date',
            cell: ({ created_at }) => showTime(created_at),
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (report) => (
              <span className="flex gap-2">
                <Button onClick={() => setDeciding({ report, approve: true })}>
                  Approve
                  <span className="sr-only">
                    {`: ${teamOf(report.account_id)}`}
                  </span>
                </Button>
                <Button onClick={() => setDeciding({ report, approve: false })}>
                  Refuse
                  <span className="sr-only">
                    {`: ${teamOf(report.account_id)}`}
                  </span>
                </Button>
              </span>
            ),
          },
        ]}
      />
      <StaffConfirm
        open={deciding !== null}
        onOpenChange={() => setDeciding(null)}
        title={
          approve ? 'Approve the bounce report' : 'Refuse the bounce report'
        }
        description={
          deciding &&
          (approve
            ? `${teamOf(deciding.report.account_id)} gets ${showNumber(deciding.report.credits)} credits back.`
            : `${teamOf(deciding.report.account_id)} gets no credits for these addresses.`)
        }
        confirmLabel={approve ? 'Approve' : 'Refuse'}
        cancelLabel="Go back"
        danger={!approve}
        reasonRequired
        onConfirm={async (reason) => {
          const { report } = deciding!;
          try {
            await core(`/bounces/${report.id}/decision`, 'POST', {
              approve,
              reason,
            });
          } finally {
            await mutate();
          }
          toast.success(
            approve
              ? 'The credits go back to the customer.'
              : 'The report is refused.'
          );
        }}
      />
    </section>
  );
};
