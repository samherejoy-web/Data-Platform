/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import Link from 'next/link';
import { useRouter } from 'next/router';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Alert } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { reloadCore, useCore, useNames } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import {
  type Batch,
  isWorking,
  showSize,
  sourceClasses,
  statusOf,
  uploadFile,
} from '@/lib/admin/imports';
import { RequestError, core, textOf } from '@/lib/admin/request';
import { AdminPage, LoadError } from '../AdminPage';
import { useUnsaved } from '../useUnsaved';

const TYPES = '.csv,.tsv,.txt,.xlsx,.parquet,.zip,.gz';

/** An import on the server that waits for the other parts of its file. */
type Upload = {
  /** The file and the answers of the form. A change of them needs a new import. */
  key: string;
  batch: Batch & { part_bytes: number };
  sent: Set<number>;
};

const NewImport = ({
  onBusy,
  onCancel,
}: {
  onBusy: (busy: boolean) => void;
  onCancel: () => void;
}) => {
  const router = useRouter();
  const [share, setShare] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState('');
  const [canContinue, setCanContinue] = useState(false);
  const running = useRef(false);
  const upload = useRef<Upload | null>(null);
  const stop = useRef<AbortController | null>(null);
  const busy = share !== null;
  // The browser can go back during an upload. Then the upload stops.
  useEffect(() => () => stop.current?.abort(), []);
  // The upload ends when the page closes.
  useUnsaved(busy);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (running.current) return;
    const form = new FormData(event.currentTarget);
    const file = form.get('file') as File;
    const source_name = String(form.get('source_name')).trim();
    const priority = String(form.get('priority')).trim();
    const missing = {
      ...(!file.size && { file: 'Select a file that is not empty.' }),
      ...(!source_name && { source_name: 'Write the name of the source.' }),
      ...(!priority && { priority: 'Write a number from 0 to 100.' }),
    };
    setErrors(missing);
    setProblem('');
    if (Object.keys(missing).length) return;
    running.current = true;
    onBusy(true);
    setShare(0);
    setCanContinue(false);
    const { signal } = (stop.current = new AbortController());
    const data = {
      filename: file.name,
      size_bytes: file.size,
      source_name,
      source_class: form.get('source_class'),
      source_date: form.get('source_date') || null,
      priority: Number(priority),
    };
    const key = JSON.stringify([data, file.lastModified]);
    try {
      if (upload.current?.key !== key)
        upload.current = {
          key,
          batch: await core('/imports', 'POST', data),
          sent: new Set(),
        };
      const { batch, sent } = upload.current;
      await uploadFile(file, batch, setShare, { sent, signal });
      onBusy(false);
      await router.push(`/admin/imports/${batch.id}`);
    } catch (error) {
      if (signal.aborted) return;
      running.current = false;
      // This import does not take more parts, so the next upload makes a new one.
      if (
        error instanceof RequestError &&
        (error.status === 404 || error.code === 'wrong_status')
      )
        upload.current = null;
      setCanContinue(upload.current?.key === key);
      onBusy(false);
      setShare(null);
      const fields = error instanceof RequestError ? error.fields : {};
      if (fields.size_bytes) fields.file = fields.size_bytes;
      setErrors(fields);
      if (!Object.keys(fields).length) setProblem(textOf(error));
    }
  };

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      {problem && (
        <Alert status="error">
          <p>{problem}</p>
          {canContinue && (
            <p className="mt-1">
              Select Upload to continue. The parts that arrived stay on the
              server.
            </p>
          )}
        </Alert>
      )}
      <Field
        label="File"
        hint="CSV, Excel, Parquet, or the zip file of the connector. 5 GB maximum."
        error={errors.file ?? errors.filename}
        required
      >
        {(props) => (
          <Input
            {...props}
            type="file"
            name="file"
            accept={TYPES}
            disabled={busy}
            className="h-auto py-1.5"
          />
        )}
      </Field>
      <Field
        label="Source name"
        hint="For example the name of the partner."
        error={errors.source_name}
        required
      >
        {(props) => (
          <Input {...props} name="source_name" maxLength={80} disabled={busy} />
        )}
      </Field>
      <Field label="Kind of source" error={errors.source_class}>
        {(props) => (
          <Select {...props} name="source_class" disabled={busy}>
            {sourceClasses.map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label="Date of the data"
          hint="The newest source wins."
          error={errors.source_date}
        >
          {(props) => (
            <Input {...props} type="date" name="source_date" disabled={busy} />
          )}
        </Field>
        <Field
          label="Priority"
          hint="0 to 100. For sources with the same date."
          error={errors.priority}
        >
          {(props) => (
            <Input
              {...props}
              type="number"
              name="priority"
              min={0}
              max={100}
              defaultValue={50}
              disabled={busy}
            />
          )}
        </Field>
      </div>
      {busy && (
        <div>
          <p className="mb-1.5">{`Upload: ${Math.floor(share * 100)}%. Keep this page open.`}</p>
          <progress
            aria-label="Upload"
            value={share}
            max={1}
            className="h-2 w-full accent-act"
          />
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" busy={busy}>
          Upload
        </Button>
      </div>
    </form>
  );
};

export const StatusBadge = ({ status }: Pick<Batch, 'status'>) => (
  <Badge tone={statusOf[status].tone}>{statusOf[status].text}</Badge>
);

export const Imports = () => {
  const { data, error, isLoading, mutate } = useCore<Batch[]>(
    '/imports',
    (rows) => (rows?.some(({ status }) => isWorking(status)) ? 3000 : 0)
  );
  const { nameOf } = useNames();
  const [adding, setAdding] = useState(false);
  const busy = useRef(false);
  const close = () => {
    if (busy.current) return;
    setAdding(false);
    // A failed upload can leave a row in the list.
    void reloadCore('/imports');
  };
  return (
    <AdminPage
      title="Imports"
      description="Files with persons and companies. Each import can be undone."
      action={
        <Button variant="primary" onClick={() => setAdding(true)}>
          New import
        </Button>
      }
    >
      <DataTable
        label="Imports"
        rows={data ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        empty="No imports yet"
        columns={[
          {
            key: 'filename',
            header: 'File',
            wrap: true,
            cell: ({ id, filename, table_name }) => (
              <span>
                <Link
                  href={`/admin/imports/${id}`}
                  className="font-medium underline"
                >
                  {filename}
                </Link>
                {table_name && table_name !== filename && (
                  <span className="block text-[13px] text-mut">
                    {table_name}
                  </span>
                )}
              </span>
            ),
          },
          { key: 'source_name', header: 'Source', wrap: true },
          {
            key: 'status',
            header: 'Status',
            cell: ({ status }) => <StatusBadge status={status} />,
          },
          {
            key: 'read',
            header: 'Rows',
            align: 'end',
            cell: ({ counts }) => (counts ? showNumber(counts.read) : '–'),
          },
          {
            key: 'size_bytes',
            header: 'Size',
            align: 'end',
            cell: ({ size_bytes }) => showSize(size_bytes),
          },
          {
            key: 'created_by',
            header: 'By',
            cell: ({ created_by }) => nameOf(created_by),
          },
          {
            key: 'created_at',
            header: 'Created at',
            cell: ({ created_at }) => showTime(created_at),
          },
        ]}
      />
      <Dialog open={adding} onOpenChange={close} title="New import">
        <NewImport
          onCancel={close}
          onBusy={(value) => {
            busy.current = value;
          }}
        />
      </Dialog>
    </AdminPage>
  );
};
