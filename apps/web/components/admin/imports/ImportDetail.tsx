/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import Link from 'next/link';
import { useState } from 'react';
import { Alert } from '@/components/shared';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { PageState } from '@/components/ui/page-state';
import { useCore, useNames } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import {
  type Batch,
  type BatchDetail,
  type Counts,
  type Reject,
  canContinue,
  isWorking,
  reasonOf,
  showSize,
  sourceClasses,
} from '@/lib/admin/imports';
import { RequestError, core, isConflict, textOf } from '@/lib/admin/request';
import { AdminPage, LoadError } from '../AdminPage';
import { StaffConfirm } from '../StaffConfirm';
import { StatusBadge } from './Imports';
import { Mapping } from './Mapping';

// The server gives this number of rows in one answer.
const REJECT_PAGE = 500;

const countLabels: [Exclude<keyof Counts, 'no_market'>, string][] = [
  ['read', 'Rows read'],
  ['created', 'New records'],
  ['merged', 'Joined with a record'],
  ['rejected', 'Rejected'],
  ['quarantined', 'Not readable'],
];

const CountList = ({ counts, label }: { counts: Counts; label: string }) => (
  <dl aria-label={label} className="grid grid-cols-2 gap-4 sm:grid-cols-5">
    {countLabels.map(([name, text]) => (
      <div key={name}>
        <dt className="text-sm text-mut">{text}</dt>
        <dd className="text-[21px] font-semibold tabular-nums">
          {showNumber(counts[name])}
        </dd>
      </div>
    ))}
  </dl>
);

const Rejects = ({ id, total }: { id: string; total: number }) => {
  const [after, setAfter] = useState<number[]>([0]);
  const start = after[after.length - 1];
  const { data, error, isLoading, mutate } = useCore<Reject[]>(
    // The server does not read `total`. With it, a new number of rows loads the list again.
    `/imports/${id}/rejects?after=${start}&total=${total}`
  );
  const rows = data ?? [];
  return (
    <section aria-label="Rows without a record" className="space-y-3">
      <h2 className="text-[17px] font-semibold">Rows without a record</h2>
      <DataTable
        label="Rows without a record"
        rows={rows}
        rowKey={({ row_number }) => row_number}
        loading={isLoading}
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        empty="No rows"
        columns={[
          {
            key: 'row_number',
            header: 'Row in the file',
            cell: ({ row_number }) => showNumber(row_number),
          },
          {
            key: 'kind',
            header: 'Kind',
            cell: ({ kind }) =>
              kind === 'rejected' ? 'Rejected' : 'Not readable',
          },
          {
            key: 'reason',
            header: 'Reason',
            wrap: true,
            cell: ({ reason }) => reasonOf(reason),
          },
        ]}
      />
      {(after.length > 1 || rows.length === REJECT_PAGE) && (
        <nav
          aria-label="Pages of rows"
          className="flex items-center justify-end gap-3"
        >
          <Button
            disabled={after.length === 1}
            onClick={() => setAfter(after.slice(0, -1))}
          >
            Previous
          </Button>
          <Button
            disabled={!isLoading && rows.length < REJECT_PAGE}
            // The old rows stay during the load, and their last number is not the next place.
            busy={isLoading}
            onClick={() =>
              setAfter([...after, rows[rows.length - 1].row_number])
            }
          >
            Next
          </Button>
        </nav>
      )}
    </section>
  );
};

const workTexts: Partial<Record<Batch['status'], string>> = {
  profiling: 'The server reads the columns of the file.',
  dry_run:
    'The server reads the first 10,000 rows and changes no record. Then you see the result.',
  running: 'The import runs. You can close this page.',
  undoing: 'The server removes the values of this import.',
};

const Steps = ({
  batch,
  unsaved,
  reload,
}: {
  batch: BatchDetail;
  unsaved: boolean;
  reload: () => Promise<unknown>;
}) => {
  const [asking, setAsking] = useState<'start' | 'undo' | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const { id, version, status, dry_counts, counts } = batch;
  const blocked = unsaved || Object.keys(batch.problems).length > 0;
  const dryRun = async () => {
    if (busy) return;
    setBusy(true);
    setProblem('');
    try {
      await core(`/imports/${id}/dry-run`, 'POST', { version });
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      await reload();
      setBusy(false);
    }
  };
  const act = async (path: string, body: object = {}) => {
    try {
      await core(`/imports/${id}/${path}`, 'POST', { version, ...body });
    } catch (error) {
      if (!isConflict(error)) throw error;
      await reload();
      throw new RequestError(
        409,
        'version_conflict',
        'Someone changed this import. The page shows the new state now.'
      );
    }
    await reload();
  };
  // The import continues at the row where it stopped. Without columns, the read starts again.
  const again = canContinue(batch)
    ? () => act(batch.columns.length ? 'start' : 'complete')
    : null;
  const repeat = async () => {
    if (busy || !again) return;
    setBusy(true);
    setProblem('');
    try {
      await again();
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };
  const isOpen = status === 'mapping' || status === 'ready';
  const canStart = status === 'ready' && batch.dry_run_current;
  // Before the start, the import wrote no record.
  const canUndo = status === 'done' || (status === 'failed' && counts !== null);
  const shown = isOpen && canStart ? dry_counts : counts;
  return (
    <Card
      title={
        isOpen
          ? 'Dry run'
          : status === 'uploading'
            ? 'The upload is not complete'
            : 'Result'
      }
      description={
        workTexts[status] ??
        (isOpen
          ? 'A dry run reads the first 10,000 rows and changes no record.'
          : undefined)
      }
      footer={
        (isOpen || canUndo || again) && (
          <>
            {isOpen && (
              <Button
                variant={canStart ? 'secondary' : 'primary'}
                disabled={blocked}
                busy={busy}
                onClick={() => void dryRun()}
              >
                Dry run
              </Button>
            )}
            {canStart && (
              <Button
                variant="primary"
                disabled={blocked}
                onClick={() => setAsking('start')}
              >
                Start the import
              </Button>
            )}
            {again && (
              <Button
                variant="primary"
                busy={busy}
                onClick={() => void repeat()}
              >
                Try again
              </Button>
            )}
            {canUndo && (
              <Button variant="danger" onClick={() => setAsking('undo')}>
                Undo the import
              </Button>
            )}
          </>
        )
      }
    >
      <div className="space-y-3">
        {problem && <Alert status="error">{problem}</Alert>}
        {batch.error_code && (
          <Alert status="error">{reasonOf(batch.error_code)}</Alert>
        )}
        {status === 'uploading' && (
          <p>
            The page with the upload is open in a different tab, or the upload
            stopped. If it stopped, make a new import.
          </p>
        )}
        {isWorking(status) && (
          <progress aria-label="Progress" className="h-2 w-full accent-act" />
        )}
        {shown && (
          <CountList
            counts={shown}
            label={isOpen ? 'Result of the dry run' : 'Counts'}
          />
        )}
        {!!shown?.no_market && (
          <Alert status="error">
            {showNumber(shown.no_market)}{' '}
            {shown.no_market === 1 ? 'row' : 'rows'} with people have no country
            that we can read. Customers cannot find these people until a source
            gives their country.
          </Alert>
        )}
        {status === 'undone' && <p>The values of this import are removed.</p>}
      </div>
      <StaffConfirm
        open={asking === 'start'}
        onOpenChange={() => setAsking(null)}
        title="Start the import"
        description={`The import writes the records of ${batch.filename}. You can undo it later.`}
        confirmLabel="Start"
        onConfirm={() => act('start')}
      />
      <StaffConfirm
        open={asking === 'undo'}
        onOpenChange={() => setAsking(null)}
        title="Undo the import"
        description="This removes all values of this import. Values of other imports stay. You cannot reverse it."
        confirmLabel="Undo"
        danger
        reasonRequired
        onConfirm={(reason) => act('undo', { reason })}
      />
    </Card>
  );
};

export const ImportDetail = ({ id }: { id: string }) => {
  const { data, error, mutate } = useCore<BatchDetail>(
    `/imports/${id}`,
    (batch) => (isWorking(batch?.status) ? 1500 : 0)
  );
  const { nameOf } = useNames();
  const [unsaved, setUnsaved] = useState(false);
  const back = (
    <Link href="/admin/imports" className={buttonClass()}>
      All imports
    </Link>
  );
  if (!data)
    return (
      <AdminPage title="Import" action={back}>
        {error ? (
          <LoadError error={error} onRetry={mutate} />
        ) : (
          <PageState kind="loading" />
        )}
      </AdminPage>
    );
  const isOpen = data.status === 'mapping' || data.status === 'ready';
  const { counts } = data;
  const refused = counts ? counts.rejected + counts.quarantined : 0;
  const kind = sourceClasses.find(([name]) => name === data.source_class)?.[1];
  return (
    <AdminPage
      title={data.filename}
      description={[
        data.table_name !== data.filename && data.table_name,
        data.source_name,
        kind,
        data.source_date,
        showSize(data.size_bytes),
        `${nameOf(data.created_by)}, ${showTime(data.created_at)}`,
      ]
        .filter(Boolean)
        .join(' · ')}
      action={back}
    >
      <p role="status">
        <StatusBadge status={data.status} />
      </p>
      {isOpen && (
        <Mapping
          batch={data}
          onUnsaved={setUnsaved}
          onSaved={(next) => mutate(next, { revalidate: false })}
        />
      )}
      <Steps batch={data} unsaved={unsaved} reload={() => mutate()} />
      {/* During the import, the list grows. So it comes at the end. */}
      {refused > 0 && !isOpen && !isWorking(data.status) && (
        <Rejects key={refused} id={id} total={refused} />
      )}
    </AdminPage>
  );
};
