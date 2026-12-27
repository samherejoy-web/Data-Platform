/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import Link from 'next/link';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import type { JobRow } from '@/lib/admin/control';
import { showTime } from '@/lib/admin/format';
import { core } from '@/lib/admin/request';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { usePages } from './usePages';

const STATES = {
  queued: 'Waits',
  running: 'Runs',
  done: 'Done',
  failed: 'Failed',
};
const TONES = {
  queued: 'neutral',
  running: 'warning',
  done: 'success',
  failed: 'danger',
} as const;

type Action = { job: JobRow } | { entity: 'person' | 'company' };

const Target = ({ job }: { job: JobRow }) =>
  job.kind.startsWith('import') && job.target ? (
    <Link
      href={`/admin/imports/${job.target}`}
      className="underline underline-offset-2"
    >
      {`Import ${job.target.slice(0, 8)}`}
    </Link>
  ) : (
    <>{job.target ?? '–'}</>
  );

/** The work of the worker. A failed index job can start again here. */
export const Jobs = (_: Pick<StaffPageProps, 'staff'>) => {
  const [status, setStatus] = useState('');
  const { rows, loaded, error, busy, more, loadMore, reload } =
    usePages<JobRow>(`/jobs${status && `?status=${status}`}`);
  const [action, setAction] = useState<Action | null>(null);
  const restarts = action !== null && 'job' in action;

  return (
    <AdminPage
      title="Jobs"
      description="The work that runs in the background. The newest jobs are first."
    >
      <Card
        title="Search index"
        description="Makes the index again from the database. The search works during this time."
      >
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setAction({ entity: 'person' })}>
            Make the index of people again
          </Button>
          <Button onClick={() => setAction({ entity: 'company' })}>
            Make the index of companies again
          </Button>
        </div>
      </Card>
      <div className="max-w-xs">
        <Field label="State">
          {(props) => (
            <Select
              {...props}
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="">All</option>
              {Object.entries(STATES).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      <DataTable
        label="Jobs"
        rows={rows}
        rowKey={({ id }) => id}
        loading={busy && !loaded}
        empty="No jobs with this state"
        error={error && !loaded && <LoadError error={error} onRetry={reload} />}
        columns={[
          { key: 'id', header: 'Job' },
          {
            key: 'kind',
            header: 'Work',
            cell: ({ kind }) => kind.replace(/[_.]/g, ' '),
          },
          {
            key: 'target',
            header: 'For',
            cell: (job) => <Target job={job} />,
          },
          {
            key: 'status',
            header: 'State',
            cell: ({ status }) => (
              <Badge tone={TONES[status]}>{STATES[status]}</Badge>
            ),
          },
          { key: 'attempt', header: 'Attempts', align: 'end' },
          { key: 'error', header: 'Fault', cell: ({ error }) => error ?? '–' },
          {
            key: 'created_at',
            header: 'Start',
            cell: ({ created_at }) => showTime(created_at),
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (job) =>
              job.can_restart ? (
                <Button onClick={() => setAction({ job })}>
                  Start again
                  <span className="sr-only">{`: job ${job.id}`}</span>
                </Button>
              ) : job.restarted_as ? (
                `Again as ${job.restarted_as}`
              ) : (
                '–'
              ),
          },
        ]}
      />
      {more && (
        <Button busy={busy} onClick={loadMore}>
          Show older jobs
        </Button>
      )}
      <StaffConfirm
        open={action !== null}
        onOpenChange={() => setAction(null)}
        title={restarts ? 'Start the job again' : 'Make the index again'}
        description={
          restarts
            ? 'A new job does the same work. This is possible one time.'
            : 'With many records, this work needs hours.'
        }
        confirmLabel={restarts ? 'Start again' : 'Make the index'}
        reasonRequired
        onConfirm={async (reason) => {
          if (!action) return;
          if ('job' in action)
            await core(`/jobs/${action.job.id}/restart`, 'POST', { reason });
          else
            await core('/search/rebuild', 'POST', {
              entity: action.entity,
              reason,
            });
          await reload();
          toast.success('The job waits for the worker.');
        }}
      />
    </AdminPage>
  );
};
