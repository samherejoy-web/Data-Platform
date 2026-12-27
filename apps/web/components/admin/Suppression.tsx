/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { type FormEvent, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { type Column, DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import {
  type Entry,
  type FileAnswer,
  type Reversal,
  partsOf,
  sumOf,
} from '@/lib/admin/control';
import { useNames, useStaffData } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import { core, sendLines, textOf } from '@/lib/admin/request';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { FormError, ReasonAndButtons, useStaffForm } from './StaffForm';
import { usePages } from './usePages';

const KINDS = {
  email: 'Email',
  phone: 'Phone',
  linkedin: 'LinkedIn address',
};
const SOURCES = {
  support: 'Support request',
  legal: 'Legal request',
  opt_out: 'Opt-out page',
  buyer: 'Buyer',
  state_list: 'List of a state',
};
const NO_CONTACT = 'Do not write an email address or a phone number here.';
const MAX_FILE_BYTES = 16 * 1024 * 1024;

const KindAndValue = ({ error }: { error?: string }) => {
  const [kind, setKind] = useState('email');
  return (
    <div className="grid gap-4 sm:grid-cols-3">
      <Field label="Kind">
        {(props) => (
          <Select
            {...props}
            name="kind"
            value={kind}
            onChange={(event) => setKind(event.target.value)}
          >
            {Object.entries(KINDS).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Value" error={error} required>
        {(props) => (
          <Input
            {...props}
            name="value"
            maxLength={500}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
          />
        )}
      </Field>
      {kind === 'phone' && (
        <Field label="Country" hint="Only for a number without a country code.">
          {(props) => <Input {...props} name="country" maxLength={100} />}
        </Field>
      )}
    </div>
  );
};

const keyOf = (form: FormData) => {
  const value = String(form.get('value')).trim();
  if (!value) throw new FormError({ value: 'Write a value.' });
  const country = String(form.get('country') ?? '').trim();
  return { kind: form.get('kind'), value, country: country || null };
};

const SourceField = () => (
  <Field label="The request is from">
    {(props) => (
      <Select {...props} name="source">
        {Object.entries(SOURCES).map(([value, text]) => (
          <option key={value} value={value}>
            {text}
          </option>
        ))}
      </Select>
    )}
  </Field>
);

const AddForm = ({ onDone }: { onDone: () => Promise<unknown> }) => {
  const { errors, busy, submit } = useStaffForm(
    async (form, reason) => {
      const { added } = await core<{ added: number }>('/suppression', 'POST', {
        keys: [keyOf(form)],
        source: form.get('source'),
        reason,
      });
      return added
        ? 'The person is on the list. The records go away now.'
        : 'This value was on the list before.';
    },
    { onDone }
  );
  return (
    <Card
      title="Add a person"
      description="All records with this value go away from the search, the exports and new imports."
    >
      <form onSubmit={submit} noValidate className="grid gap-4">
        <KindAndValue error={errors.value} />
        <SourceField />
        <ReasonAndButtons
          error={errors.reason}
          hint={NO_CONTACT}
          busy={busy}
          label="Add to the list"
        />
      </form>
    </Card>
  );
};

const FileForm = ({ onDone }: { onDone: () => Promise<unknown> }) => {
  const [result, setResult] = useState<FileAnswer | null>(null);
  const { errors, busy, submit } = useStaffForm(
    async (form, reason) => {
      setResult(null);
      const file = form.get('file');
      if (!(file instanceof File) || !file.size)
        throw new FormError({ file: 'Select a file.' });
      if (file.size > MAX_FILE_BYTES)
        throw new FormError({ file: 'The file can have 16 MB at most.' });
      const country = String(form.get('country')).trim();
      const query = new URLSearchParams({
        source: String(form.get('source')),
        reason,
        ...(country && { country }),
      });
      const answers: { first: number; answer: FileAnswer }[] = [];
      // A value that comes again makes no second entry. So after a fault, the person sends the
      // same file again.
      for (const { first, lines } of partsOf(await file.text()))
        answers.push({
          first,
          answer: await sendLines<FileAnswer>(
            `/suppression/file?${query}`,
            lines
          ),
        });
      const sum = sumOf(answers);
      setResult(sum);
      return `${showNumber(sum.added)} entries are new.`;
    },
    { onDone }
  );
  return (
    <Card
      title="Add a file"
      description="A text or CSV file. The first cell of each line has an email, a phone number or a LinkedIn address. We do not keep the file."
    >
      <form onSubmit={submit} noValidate className="grid gap-4">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="File" error={errors.file} required>
            {(props) => (
              <Input
                {...props}
                name="file"
                type="file"
                accept=".csv,.txt,.tsv"
              />
            )}
          </Field>
          <Field
            label="Country of the phone numbers"
            hint="Only for numbers without a country code."
          >
            {(props) => <Input {...props} name="country" maxLength={100} />}
          </Field>
          <SourceField />
        </div>
        <ReasonAndButtons
          error={errors.reason}
          hint={NO_CONTACT}
          busy={busy}
          label="Add the file"
        />
      </form>
      <p role="status" className={result ? 'mt-3' : 'sr-only'}>
        {result &&
          `${showNumber(result.added)} new, ${showNumber(result.already)} on the list before, ${showNumber(result.refused)} not correct.` +
            (result.refused_lines.length
              ? ` Lines that are not correct: ${result.refused_lines.join(', ')}${result.refused > result.refused_lines.length ? ' and more' : ''}.`
              : '')}
      </p>
    </Card>
  );
};

const Find = ({ columns }: { columns: Column<Entry>[] }) => {
  const [found, setFound] = useState<Entry[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem('');
    setFound(null);
    try {
      setFound(await core<Entry[]>('/suppression/find', 'POST', keyOf(form)));
    } catch (error) {
      setProblem(
        error instanceof FormError ? error.fields.value : textOf(error)
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card
      title="Find a person"
      description="Nobody can read a value from the list, so write the full value."
    >
      <form
        role="search"
        aria-label="Find a person"
        onSubmit={submit}
        noValidate
        className="grid gap-4"
      >
        <KindAndValue error={problem} />
        <div className="flex justify-end">
          <Button type="submit" busy={busy}>
            Find
          </Button>
        </div>
      </form>
      {found && (
        <div className="mt-4">
          <DataTable
            label="Entries of this person"
            rows={found}
            rowKey={({ id }) => id}
            empty="This value is not on the list"
            columns={columns}
          />
        </div>
      )}
    </Card>
  );
};

type Decision = { reversal: Reversal; action: 'approve' | 'cancel' };

const Reversals = ({
  role,
  list,
  onDone,
}: {
  role: string;
  list: ReturnType<typeof usePages<Reversal>>;
  onDone: () => Promise<unknown>;
}) => {
  const { nameOf } = useNames();
  const { data: me } = useStaffData<{ id: string }>('/me');
  const [deciding, setDeciding] = useState<Decision | null>(null);
  const approves = deciding?.action === 'approve';
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Requests to remove an entry</h2>
      <DataTable
        label="Requests to remove an entry"
        rows={list.rows}
        rowKey={({ id }) => id}
        loading={list.busy && !list.loaded}
        empty="No requests yet"
        error={
          list.error &&
          !list.loaded && <LoadError error={list.error} onRetry={list.reload} />
        }
        columns={[
          { key: 'entry_id', header: 'Entry' },
          {
            key: 'status',
            header: 'State',
            wrap: true,
            cell: ({ status, apply_after }) =>
              status !== 'waiting'
                ? status
                : apply_after
                  ? `You are the only superadmin, so it starts on ${showTime(apply_after)}.`
                  : 'A second person must approve it.',
          },
          {
            key: 'requested_by',
            header: 'Person',
            wrap: true,
            cell: ({ requested_by }) => nameOf(requested_by),
          },
          { key: 'reason', header: 'Reason', wrap: true },
          {
            key: 'created_at',
            header: 'Date',
            cell: ({ created_at }) => showTime(created_at),
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (reversal) =>
              reversal.status === 'waiting' && (
                <span className="flex gap-2">
                  {role === 'superadmin' &&
                    me &&
                    reversal.requested_by !== me.id && (
                      <Button
                        onClick={() =>
                          setDeciding({ reversal, action: 'approve' })
                        }
                      >
                        Approve
                        <span className="sr-only">{`: entry ${reversal.entry_id}`}</span>
                      </Button>
                    )}
                  <Button
                    onClick={() => setDeciding({ reversal, action: 'cancel' })}
                  >
                    Cancel
                    <span className="sr-only">{`: entry ${reversal.entry_id}`}</span>
                  </Button>
                </span>
              ),
          },
        ]}
      />
      {list.more && (
        <Button busy={list.busy} onClick={list.loadMore}>
          Show older requests
        </Button>
      )}
      <StaffConfirm
        open={deciding !== null}
        onOpenChange={() => setDeciding(null)}
        title={approves ? 'Remove the entry' : 'Cancel the request'}
        description={
          approves
            ? 'The records of this person can be sold again.'
            : 'The entry stays on the list.'
        }
        confirmLabel={approves ? 'Remove the entry' : 'Cancel the request'}
        cancelLabel="Go back"
        danger={approves}
        onConfirm={async () => {
          const { reversal, action } = deciding!;
          try {
            await core(
              `/suppression/reversals/${reversal.id}/${action}`,
              'POST'
            );
          } finally {
            await onDone();
          }
          toast.success(
            action === 'approve'
              ? 'The entry has no effect now.'
              : 'The request is cancelled.'
          );
        }}
      />
    </section>
  );
};

/** The persons whose records we never sell. The list has no value that a person can read. */
export const Suppression = ({ staff }: Pick<StaffPageProps, 'staff'>) => {
  const { nameOf } = useNames();
  const reverses = staff.role !== 'support';
  const entries = usePages<Entry>('/suppression');
  const reversals = usePages<Reversal>(
    reverses ? '/suppression/reversals' : null
  );
  const [removing, setRemoving] = useState<Entry | null>(null);
  const reload = () => Promise.all([entries.reload(), reversals.reload()]);

  const columns: Column<Entry>[] = [
    { key: 'id', header: 'Entry' },
    { key: 'kind', header: 'Kind', cell: ({ kind }) => KINDS[kind] ?? kind },
    {
      key: 'source',
      header: 'From',
      cell: ({ source }) => SOURCES[source as keyof typeof SOURCES] ?? source,
    },
    {
      key: 'reversed',
      header: 'State',
      cell: ({ reversed }) => (
        <Badge tone={reversed ? 'neutral' : 'success'}>
          {reversed ? 'Removed' : 'Active'}
        </Badge>
      ),
    },
    { key: 'reason', header: 'Reason', wrap: true },
    {
      key: 'created_by',
      header: 'Person',
      wrap: true,
      cell: ({ created_by }) =>
        created_by.startsWith('system:') ? 'System' : nameOf(created_by),
    },
    {
      key: 'created_at',
      header: 'Date',
      cell: ({ created_at }) => showTime(created_at),
    },
  ];
  if (reverses)
    columns.push({
      key: 'actions',
      header: 'Actions',
      cell: (entry) =>
        !entry.reversed && (
          <Button onClick={() => setRemoving(entry)}>
            Remove
            <span className="sr-only">{`: entry ${entry.id}`}</span>
          </Button>
        ),
    });

  return (
    <AdminPage
      title="Suppression"
      description="The persons whose records we never sell."
    >
      <div className="grid items-start gap-[18px] xl:grid-cols-2">
        <AddForm onDone={reload} />
        <FileForm onDone={reload} />
      </div>
      <Find columns={columns.filter(({ key }) => key !== 'actions')} />
      <section className="space-y-3">
        <h2 className="text-[17px] font-semibold">Entries</h2>
        <DataTable
          label="Entries"
          rows={entries.rows}
          rowKey={({ id }) => id}
          loading={entries.busy && !entries.loaded}
          empty="No entries yet"
          error={
            entries.error &&
            !entries.loaded && (
              <LoadError error={entries.error} onRetry={entries.reload} />
            )
          }
          columns={columns}
        />
        {entries.more && (
          <Button busy={entries.busy} onClick={entries.loadMore}>
            Show older entries
          </Button>
        )}
      </section>
      {reverses && (
        <Reversals role={staff.role} list={reversals} onDone={reload} />
      )}
      <StaffConfirm
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        title={`Remove entry ${removing?.id ?? ''}`}
        description="A second person must approve this. Until then, the entry stays active."
        confirmLabel="Ask for the removal"
        reasonRequired
        onConfirm={async (reason) => {
          await core(`/suppression/${removing!.id}/reverse`, 'POST', {
            reason,
          });
          await reload();
          toast.success('The request waits.');
        }}
      />
    </AdminPage>
  );
};
