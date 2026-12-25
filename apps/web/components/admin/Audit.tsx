/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import cn from 'classnames';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useCore, useNames, useStaffData } from '@/lib/admin/data';
import { changesOf, dayRange, showTime } from '@/lib/admin/format';
import { AdminPage, LoadError } from './AdminPage';
import { Chain } from './Chain';

type Row = {
  id: number;
  at: string;
  actor_id: string;
  staff_role?: string | null;
  action: string;
  target: string;
  before: unknown;
  after: unknown;
  reason: string | null;
};
type Page = { rows: Row[]; next_cursor: string | null };

// The web app writes these. See lib/staff and scripts/staff-grant.mts.
const STAFF_ACTIONS = [
  'granted',
  'role_changed',
  'disabled',
  'enabled',
  'second_factor_set',
  'second_factor_reset',
  'recovery_code_used',
];

const noFilter = { actor: '', action: '', first: '', last: '' };
type Filter = typeof noFilter;

const pathOf = (base: string, filter: Filter, cursor?: string) => {
  const { actor, action, first, last } = filter;
  const query = new URLSearchParams({
    ...(actor && { actor }),
    ...(action && { action }),
    ...dayRange(first, last),
    ...(cursor && { cursor }),
  });
  return query.size ? `${base}?${query}` : base;
};

/** The label of the changed thing if the row has one. An ID alone says little. */
const labelOf = ({ before, after }: Row) => {
  for (const value of [after, before]) {
    const { label, product_name } = (value ?? {}) as Record<string, unknown>;
    const name = label ?? product_name;
    if (typeof name === 'string') return name;
  }
  return null;
};

const Details = ({
  row,
  nameOf,
  onClose,
}: {
  row: Row | null;
  nameOf: (id: string) => string;
  onClose: () => void;
}) => (
  <Dialog
    open={row !== null}
    onOpenChange={onClose}
    title={row?.action}
    description={
      row && `${nameOf(row.actor_id)}, ${showTime(row.at)}. Row ${row.id}.`
    }
  >
    {row && (
      <div className="space-y-4 [overflow-wrap:anywhere]">
        <p>
          <span className="text-mut">Target: </span>
          {nameOf(row.target)}
        </p>
        {row.reason && (
          <p>
            <span className="text-mut">Reason: </span>
            {row.reason}
          </p>
        )}
        <DataTable
          label="Changed values"
          rows={changesOf(row.before, row.after)}
          rowKey={({ name }) => name}
          empty="This row has no changed values"
          columns={[
            { key: 'name', header: 'Value', wrap: true },
            { key: 'before', header: 'Before', wrap: true },
            { key: 'after', header: 'After', wrap: true },
          ]}
        />
      </div>
    )}
  </Dialog>
);

// A click can turn the button off. It keeps its focus then, so it is not `disabled`.
const QuietButton = ({
  label,
  off,
  onClick,
}: {
  label: string;
  off: boolean;
  onClick: () => void;
}) => (
  <Button
    aria-disabled={off || undefined}
    className={cn(off && 'cursor-default opacity-40')}
    onClick={off ? undefined : onClick}
  >
    {label}
  </Button>
);

const Log = ({
  label,
  base,
  useData,
  actions,
  withTerminal = false,
}: {
  label: string;
  base: string;
  useData: typeof useCore;
  actions: string[];
  /** The list has rows of persons who used the command in the terminal. */
  withTerminal?: boolean;
}) => {
  const { people, nameOf } = useNames();
  const [filter, setFilter] = useState(noFilter);
  // The cursor of each page after the first one.
  const [cursors, setCursors] = useState<string[]>([]);
  const [shown, setShown] = useState<Row | null>(null);
  const { data, error, isValidating, mutate } = useData<Page>(
    pathOf(base, filter, cursors[cursors.length - 1])
  );
  const filtered = Object.values(filter).some(Boolean);
  // After an error, `data` is the page before.
  const next = error || isValidating ? null : data?.next_cursor;

  const change =
    (name: keyof Filter) => (event: { target: { value: string } }) => {
      const { value } = event.target;
      setFilter((old) => ({ ...old, [name]: value }));
      setCursors([]);
    };

  return (
    <div className="space-y-4">
      <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_auto_auto_auto]">
        <Field label="Person">
          {(props) => (
            <Select {...props} value={filter.actor} onChange={change('actor')}>
              <option value="">All persons</option>
              {withTerminal && <option value="command">Terminal</option>}
              {people.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Action">
          {(props) => (
            <Select
              {...props}
              value={filter.action}
              onChange={change('action')}
            >
              <option value="">All actions</option>
              {actions.map((action) => (
                <option key={action}>{action}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="From">
          {(props) => (
            <Input
              {...props}
              type="date"
              max="9999-12-30"
              value={filter.first}
              onChange={change('first')}
            />
          )}
        </Field>
        <Field label="To">
          {(props) => (
            <Input
              {...props}
              type="date"
              max="9999-12-30"
              value={filter.last}
              onChange={change('last')}
            />
          )}
        </Field>
        <QuietButton
          label="Clear the filter"
          off={!filtered}
          onClick={() => {
            setFilter(noFilter);
            setCursors([]);
          }}
        />
      </div>
      <DataTable
        label={label}
        rows={data?.rows ?? []}
        rowKey={({ id }) => id}
        loading={isValidating}
        error={error && <LoadError error={error} onRetry={mutate} />}
        empty={filtered ? 'No rows for this filter' : 'No rows yet'}
        columns={[
          { key: 'at', header: 'Time', cell: ({ at }) => showTime(at) },
          {
            key: 'actor_id',
            header: 'Person',
            wrap: true,
            cell: ({ actor_id }) => nameOf(actor_id),
          },
          { key: 'action', header: 'Action' },
          {
            key: 'target',
            header: 'Target',
            cell: (row) => labelOf(row) ?? nameOf(row.target),
          },
          {
            key: 'reason',
            header: 'Reason',
            cell: ({ reason }) => reason ?? '–',
          },
          {
            key: 'details',
            header: 'Values',
            cell: (row) => (
              <Button onClick={() => setShown(row)}>
                Details
                <span className="sr-only">{` of row ${row.id}`}</span>
              </Button>
            ),
          },
        ]}
      />
      <div className="flex flex-wrap items-center justify-end gap-3">
        <p role="status">{`Page ${cursors.length + 1}`}</p>
        <QuietButton
          label="Newer"
          off={!cursors.length}
          onClick={() => setCursors(cursors.slice(0, -1))}
        />
        <QuietButton
          label="Older"
          // The next page starts after the rows on the screen, so wait for them.
          off={!next}
          onClick={() => next && setCursors([...cursors, next])}
        />
      </div>
      <Details row={shown} nameOf={nameOf} onClose={() => setShown(null)} />
    </div>
  );
};

export const Audit = () => {
  const { data: actions = [] } = useCore<string[]>('/audit/actions');
  return (
    <AdminPage
      title="Audit"
      description="Each change by staff. All days and times are in UTC."
    >
      <Chain />
      <Tabs defaultValue="product">
        <TabsList aria-label="Kind of change">
          <TabsTrigger value="product">Product changes</TabsTrigger>
          <TabsTrigger value="staff">Staff access</TabsTrigger>
        </TabsList>
        <TabsContent value="product">
          <Log
            label="Product changes"
            base="/audit"
            useData={useCore}
            actions={actions}
          />
        </TabsContent>
        <TabsContent value="staff">
          <Log
            label="Staff access"
            base="/events"
            useData={useStaffData}
            actions={STAFF_ACTIONS}
            withTerminal
          />
        </TabsContent>
      </Tabs>
    </AdminPage>
  );
};
