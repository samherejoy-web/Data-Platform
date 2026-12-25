/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { Bars2Icon, EllipsisHorizontalIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { useRef, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { type Column, DataTable } from '@/components/ui/data-table';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { reloadCore, useCore } from '@/lib/admin/data';
import { type FieldRow, switches, typeLabel } from '@/lib/admin/fields';
import { showTime } from '@/lib/admin/format';
import { RequestError, core, isConflict, textOf } from '@/lib/admin/request';
import { AdminPage, LoadError } from './AdminPage';
import { FieldDialog } from './FieldForm';
import { StaffConfirm } from './StaffConfirm';
import { useReorder } from './useReorder';

const reload = () => reloadCore('/fields');

const Name = ({ label, name }: { label: string; name: string }) => (
  <span className="min-w-0">
    <span className="block">{label}</span>
    <code className="block text-[13px] text-mut">{name}</code>
  </span>
);

const common: Column<FieldRow>[] = [
  { key: 'type', header: 'Type', cell: ({ type }) => typeLabel(type) },
  { key: 'group_name', header: 'Group' },
  {
    key: 'use',
    header: 'Use',
    cell: (field) => (
      <span className="flex gap-1.5">
        {switches
          .filter(([name]) => field[name])
          .map(([name, text]) => (
            <Badge key={name}>
              {name === 'visible'
                ? 'Visible'
                : name === 'exportable'
                  ? 'Export'
                  : text}
            </Badge>
          ))}
        {field.min_plan && <Badge>{`Plan: ${field.min_plan}`}</Badge>}
      </span>
    ),
  },
];

const ActiveFields = ({
  entity,
  label,
}: {
  entity: FieldRow['entity'];
  label: string;
}) => {
  const path = `/fields?entity=${entity}`;
  const { data, error, isLoading, mutate } = useCore<FieldRow[]>(path);
  const [editing, setEditing] = useState<FieldRow | null>(null);
  const [archiving, setArchiving] = useState<FieldRow | null>(null);
  const area = useRef<HTMLDivElement>(null);
  const { rows, held, status, handleProps, moveBy } = useReorder({
    items: data ?? [],
    area,
    onSave: async (ids) => {
      try {
        const saved = await core<FieldRow[]>('/fields/reorder', 'PUT', {
          entity,
          ids,
        });
        await mutate(saved, { revalidate: false });
      } catch (problem) {
        toast.error(textOf(problem));
        // A colleague can have a new or an archived field.
        await mutate();
        throw problem;
      }
    },
  });

  return (
    <div ref={area}>
      <p className="mb-2.5 text-mut">
        Drag a row, or press Space on its handle and use the arrow keys. If two
        persons change the order, the last change stays.
      </p>
      <p
        role="status"
        aria-live="assertive"
        data-testid="move-status"
        className="sr-only"
      >
        {status}
      </p>
      <DataTable
        label={label}
        rows={rows}
        rowKey={({ id }) => id}
        loading={isLoading}
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        empty="No active fields"
        columns={[
          {
            key: 'label',
            header: 'Field',
            wrap: true,
            cell: (field) => (
              <span className="flex items-center gap-2">
                <button
                  type="button"
                  aria-label={`Move ${field.label}`}
                  aria-pressed={held === field.id}
                  className={cn(
                    'shrink-0 cursor-grab touch-none rounded-[7px] p-1.5 text-mut !-outline-offset-2 hover:bg-p2 hover:text-ink',
                    held === field.id && 'cursor-grabbing bg-p2 text-ink'
                  )}
                  {...handleProps(field.id)}
                >
                  <Bars2Icon className="size-5" aria-hidden="true" />
                </button>
                <Name label={field.label} name={field.key} />
              </span>
            ),
          },
          ...common,
          {
            key: 'actions',
            header: 'Actions',
            cell: (field) => (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="ghost"
                    className="px-2"
                    aria-label={`Actions for ${field.label}`}
                  >
                    <EllipsisHorizontalIcon
                      className="size-5"
                      aria-hidden="true"
                    />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent>
                  <DropdownMenuItem onSelect={() => setEditing(field)}>
                    Edit
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={rows[0]?.id === field.id}
                    onSelect={() => void moveBy(field.id, -1)}
                  >
                    Move up
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={rows[rows.length - 1]?.id === field.id}
                    onSelect={() => void moveBy(field.id, 1)}
                  >
                    Move down
                  </DropdownMenuItem>
                  <DropdownMenuItem danger onSelect={() => setArchiving(field)}>
                    Archive
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ),
          },
        ]}
      />
      <FieldDialog
        open={editing !== null}
        onOpenChange={() => setEditing(null)}
        field={editing ?? undefined}
        entity={entity}
        onSaved={reload}
      />
      <StaffConfirm
        open={archiving !== null}
        onOpenChange={() => setArchiving(null)}
        title={`Archive ${archiving?.label}`}
        description="Customers do not see an archived field. You can restore it for 30 days."
        confirmLabel="Archive"
        danger
        reasonRequired
        onConfirm={async (reason) => {
          const { id, version } = archiving as FieldRow;
          try {
            await core(`/fields/${id}/archive`, 'POST', { version, reason });
          } catch (problem) {
            const now = (await core<FieldRow[]>(path)).find(
              (field) => field.id === id
            );
            await reload();
            if (!isConflict(problem) || !now) throw problem;
            // The reason stays. The next try uses the version that the person sees now.
            setArchiving(now);
            throw new RequestError(
              409,
              'version_conflict',
              'Someone changed this field. The list shows the new version now. Archive it again if this is still correct.'
            );
          }
          await reload();
          toast.success('The field is in the archive.');
        }}
      />
    </div>
  );
};

const ArchivedFields = ({ onRestored }: { onRestored: () => void }) => {
  const { data, error, isLoading, mutate } = useCore<FieldRow[]>(
    '/fields?status=archived'
  );
  const [restoring, setRestoring] = useState('');
  const restore = async ({ id, version }: FieldRow) => {
    setRestoring(id);
    toast.clearErrors();
    try {
      await core(`/fields/${id}/restore`, 'POST', { version });
      await reload();
      toast.success('The field is active again.');
      // The button is not there now.
      onRestored();
    } catch (problem) {
      toast.error(textOf(problem));
      await reload();
    } finally {
      setRestoring('');
    }
  };
  return (
    <DataTable
      label="Archived fields"
      rows={data ?? []}
      rowKey={({ id }) => id}
      loading={isLoading}
      error={error && !data && <LoadError error={error} onRetry={mutate} />}
      empty="No archived fields"
      columns={[
        {
          key: 'label',
          header: 'Field',
          wrap: true,
          cell: ({ label, key }) => <Name label={label} name={key} />,
        },
        {
          key: 'entity',
          header: 'Applies to',
          cell: ({ entity }) => (entity === 'person' ? 'Person' : 'Company'),
        },
        ...common,
        {
          key: 'archived_at',
          header: 'Archived at',
          cell: ({ archived_at }) => archived_at && showTime(archived_at),
        },
        {
          key: 'actions',
          header: 'Actions',
          cell: (field) => (
            <Button
              busy={restoring === field.id}
              onClick={() => void restore(field)}
            >
              Restore
              <span className="sr-only">: {field.label}</span>
            </Button>
          ),
        },
      ]}
    />
  );
};

export const Fields = () => {
  const [tab, setTab] = useState('person');
  const [adding, setAdding] = useState(false);
  const tabs = useRef<HTMLDivElement>(null);
  return (
    <AdminPage
      title="Fields"
      description="The columns of persons and companies."
      action={
        <Button variant="primary" onClick={() => setAdding(true)}>
          Add a field
        </Button>
      }
    >
      <Tabs value={tab} onValueChange={setTab}>
        <div ref={tabs}>
          <TabsList aria-label="Kind of field">
            <TabsTrigger value="person">Person</TabsTrigger>
            <TabsTrigger value="company">Company</TabsTrigger>
            <TabsTrigger value="archived">Archived</TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="person">
          <ActiveFields entity="person" label="Person fields" />
        </TabsContent>
        <TabsContent value="company">
          <ActiveFields entity="company" label="Company fields" />
        </TabsContent>
        <TabsContent value="archived">
          <ArchivedFields
            onRestored={() =>
              tabs.current
                ?.querySelector<HTMLElement>('[data-state=active]')
                ?.focus()
            }
          />
        </TabsContent>
      </Tabs>
      <FieldDialog
        open={adding}
        onOpenChange={setAdding}
        entity={tab === 'company' ? 'company' : 'person'}
        onSaved={async ({ entity }) => {
          await reload();
          setTab(entity);
          toast.success('The field is in the list.');
        }}
      />
    </AdminPage>
  );
};
