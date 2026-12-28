/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useEffect, useState } from 'react';
import { Alert } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { type Column, DataTable } from '@/components/ui/data-table';
import { Input, Select, Textarea } from '@/components/ui/input';
import {
  type Action,
  type BatchDetail,
  type MapItem,
  type TargetField,
  type Transform,
  changeItem,
  itemsOf,
  lookupOf,
  lookupText,
  newItem,
  transformsOf,
} from '@/lib/admin/imports';
import { core, isConflict, textOf } from '@/lib/admin/request';
import { Conflict } from '../AdminPage';
import { useAskBeforeLeave, useUnsaved } from '../useUnsaved';

// Each row has a list of all fields, so a page with 500 rows is too slow.
const PAGE = 50;

const actions: [Action, string][] = [
  ['undecided', 'Select…'],
  ['map', 'Use for one field'],
  ['split_name', 'Split a full name'],
  ['join', 'Join with other columns'],
  ['ignore', 'Ignore'],
];

const FieldSelect = ({
  label,
  value,
  fields,
  first = [],
  invalid,
  onChange,
}: {
  label: string;
  value: string | null;
  fields: TargetField[];
  /** The keys that fit best. They are at the start of the list. */
  first?: string[];
  invalid?: string;
  onChange: (key: string | null) => void;
}) => {
  const best = fields.filter(({ key }) => first.includes(key));
  const group = (name: string, list: TargetField[]) =>
    list.length > 0 && (
      <optgroup label={name}>
        {list.map(({ key, label: text }) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </optgroup>
    );
  const others = (entity: TargetField['entity']) =>
    fields.filter((item) => item.entity === entity && !best.includes(item));
  return (
    <Select
      aria-label={label}
      aria-invalid={invalid ? true : undefined}
      aria-describedby={invalid}
      value={value ?? ''}
      className="min-w-[200px]"
      onChange={(event) => onChange(event.target.value || null)}
    >
      <option value="">Select a field…</option>
      {group('Suggested', best)}
      {group('Person', others('person'))}
      {group('Company', others('company'))}
    </Select>
  );
};

/** The last text of the person stays, also when one line is not a pair yet. */
const Lookup = ({
  label,
  item,
  onChange,
}: {
  label: string;
  item: MapItem;
  onChange: (argument: Record<string, string>) => void;
}) => {
  const [text, setText] = useState(() => lookupText(item.argument));
  return (
    <Textarea
      aria-label={label}
      placeholder={'UK = United Kingdom'}
      className="mt-1.5 min-w-[200px]"
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        onChange(lookupOf(event.target.value));
      }}
    />
  );
};

const textOfArgument = ({ argument }: MapItem) =>
  typeof argument === 'string' ? argument : '';

export const Mapping = ({
  batch,
  onSaved,
  onUnsaved,
}: {
  batch: BatchDetail;
  onSaved: (batch?: BatchDetail) => Promise<unknown>;
  onUnsaved: (unsaved: boolean) => void;
}) => {
  const { columns, fields, problems } = batch;
  const [items, setItems] = useState(() => itemsOf(batch));
  // The version that `items` comes from. The page can load a newer batch at any time.
  const [version, setVersion] = useState(batch.version);
  const [round, setRound] = useState(0);
  const [changed, setChanged] = useState(false);
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [conflict, setConflict] = useState(false);
  useUnsaved(changed);
  useAskBeforeLeave(changed);
  // A colleague can start the next step, and then this part goes away.
  useEffect(() => () => onUnsaved(false), [onUnsaved]);

  const edit = (next: MapItem[]) => {
    setItems(next);
    setChanged(true);
    onUnsaved(true);
  };
  const change = (index: number, value: Partial<MapItem>) =>
    edit(
      items.map((item, at) =>
        at === index ? changeItem(item, value, fields) : item
      )
    );

  const show = (next: BatchDetail) => {
    setItems(itemsOf(next));
    setVersion(next.version);
    setChanged(false);
    setConflict(false);
  };
  const reload = (next: BatchDetail) => {
    show(next);
    // The text of a lookup starts again from its values.
    setRound(round + 1);
  };
  // A colleague saved. Without edits, the page shows the new mapping. With edits, the person must
  // select, and a save with the old version gives a conflict too.
  const isOld = batch.version > version;
  if (isOld && !changed && !busy) reload(batch);

  const save = async () => {
    if (busy) return;
    setBusy(true);
    setProblem('');
    setConflict(false);
    try {
      const next = await core<BatchDetail>(
        `/imports/${batch.id}/mapping`,
        'PUT',
        { version, mapping: items }
      );
      show(next);
      await onSaved(next);
      onUnsaved(false);
    } catch (error) {
      if (isConflict(error)) setConflict(true);
      else setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };

  // After a change, the old text of the server can be wrong. The save gives the new texts.
  const problemAt = (place: string) => (changed ? undefined : problems[place]);
  const count = Object.keys(problems).length;
  const isOpen = (position: number) =>
    items[position].action === 'undecided' || problems[position] !== undefined;
  const list = onlyOpen
    ? columns.filter(({ position }) => isOpen(position))
    : columns;
  const pages = Math.max(1, Math.ceil(list.length / PAGE));
  const at = Math.min(page, pages - 1);
  const constants = items
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => item.position === null);

  const table: Column<BatchDetail['columns'][number]>[] = [
    {
      key: 'header',
      header: 'Column in the file',
      wrap: true,
      cell: ({ position, header }) => (
        <span>
          <span className="block text-[13px] text-mut">{`Column ${position + 1}`}</span>
          <span className="block">{header || <em>No header</em>}</span>
        </span>
      ),
    },
    {
      key: 'examples',
      header: 'Examples',
      wrap: true,
      cell: ({ examples, fill_rate }) => (
        <span className="text-sm">
          {examples.slice(0, 3).map((text) => (
            <span key={text} className="block max-w-[220px] truncate">
              {text}
            </span>
          ))}
          <span className="block text-mut">
            {`${Math.round(fill_rate * 100)}% filled`}
          </span>
        </span>
      ),
    },
    {
      key: 'use',
      header: 'Use',
      cell: ({ position }) => (
        <Select
          aria-label={`Use of column ${position + 1}`}
          className="min-w-[190px]"
          value={items[position].action}
          onChange={(event) =>
            change(position, { action: event.target.value as Action })
          }
        >
          {actions.map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </Select>
      ),
    },
    {
      key: 'field',
      header: 'Field',
      wrap: true,
      cell: ({ position, suggested, score, choices }) => {
        const { action, key } = items[position];
        const text = problemAt(String(position));
        const id = `problem-${position}`;
        const best = [suggested, ...choices].filter(
          (name): name is string => name !== null
        );
        const label = fields.find((item) => item.key === suggested)?.label;
        return (
          <span>
            {(action === 'map' || action === 'join') && (
              <FieldSelect
                label={`Field for column ${position + 1}`}
                value={key}
                fields={fields}
                first={best}
                invalid={text && id}
                onChange={(next) => change(position, { key: next })}
              />
            )}
            {action === 'split_name' && 'First name and last name'}
            {label && (
              <span className="mt-1 block text-[13px] text-mut">
                {`Suggestion: ${label} (score ${score})`}
              </span>
            )}
            {action === 'undecided' && suggested && (
              <Button
                className="mt-1.5"
                aria-label={`Use the suggestion for column ${position + 1}`}
                onClick={() =>
                  change(position, { action: 'map', key: suggested })
                }
              >
                Use the suggestion
              </Button>
            )}
            {text && (
              <span id={id} className="mt-1 block text-sm text-no">
                {text}
              </span>
            )}
          </span>
        );
      },
    },
    {
      key: 'options',
      header: 'Options',
      wrap: true,
      cell: ({ position }) => {
        const item = items[position];
        if (item.action === 'join')
          return (
            <span className="flex gap-2">
              <Input
                aria-label={`Text between the values of column ${position + 1}`}
                placeholder="Space"
                className="w-[90px]"
                value={textOfArgument(item)}
                onChange={(event) =>
                  change(position, { argument: event.target.value || null })
                }
              />
              <Input
                aria-label={`Place of column ${position + 1} in the join`}
                type="number"
                className="w-[80px]"
                value={item.order}
                onChange={(event) =>
                  change(position, { order: Number(event.target.value) })
                }
              />
            </span>
          );
        if (item.action !== 'map' || !item.key) return null;
        return (
          <span>
            <Select
              aria-label={`Option for column ${position + 1}`}
              className="min-w-[180px]"
              value={item.transform}
              onChange={(event) =>
                change(position, {
                  transform: event.target.value as Transform,
                })
              }
            >
              {transformsOf(fields.find(({ key }) => key === item.key)).map(
                ([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                )
              )}
            </Select>
            {item.transform === 'country_default' && (
              <Input
                aria-label={`Country for the empty cells of column ${position + 1}`}
                placeholder="India"
                className="mt-1.5"
                value={textOfArgument(item)}
                onChange={(event) =>
                  change(position, { argument: event.target.value })
                }
              />
            )}
            {item.transform === 'lookup' && (
              <Lookup
                key={round}
                label={`Values to replace in column ${position + 1}. One pair in each line: old = new`}
                item={item}
                onChange={(argument) => change(position, { argument })}
              />
            )}
          </span>
        );
      },
    },
  ];

  return (
    <section aria-label="Mapping" className="space-y-3">
      {(conflict || (isOld && changed && !busy)) && (
        <Conflict
          thing="this import"
          onReload={async () => {
            try {
              const next = await core<BatchDetail>(`/imports/${batch.id}`);
              reload(next);
              await onSaved(next);
              onUnsaved(false);
            } catch (error) {
              setProblem(textOf(error));
            }
          }}
        />
      )}
      {problem && <Alert status="error">{problem}</Alert>}
      {!changed && count > 0 && (
        <Alert status="error">
          <p>
            {count === 1
              ? 'Correct 1 problem before the dry run.'
              : `Correct ${count} problems before the dry run.`}
          </p>
          {problems.identity && <p className="mt-1">{problems.identity}</p>}
        </Alert>
      )}
      {/* An edit during the save would be lost. The save button is not here, so it keeps the focus. */}
      <fieldset disabled={busy} className="min-w-0 space-y-3">
        <Checkbox
          label="Show only the columns that need a decision"
          checked={onlyOpen}
          onChange={(event) => {
            setOnlyOpen(event.target.checked);
            setPage(0);
          }}
        />
        <DataTable
          label="Columns of the file"
          rows={list.slice(at * PAGE, (at + 1) * PAGE)}
          rowKey={({ position }) => position}
          columns={table}
          empty="No column needs a decision"
        />
        {pages > 1 && (
          <nav
            aria-label="Pages of columns"
            className="flex items-center justify-end gap-3"
          >
            <Button disabled={at === 0} onClick={() => setPage(at - 1)}>
              Previous
            </Button>
            <span>{`Page ${at + 1} of ${pages}`}</span>
            <Button disabled={at === pages - 1} onClick={() => setPage(at + 1)}>
              Next
            </Button>
          </nav>
        )}
        <fieldset className="space-y-2">
          <legend className="font-medium">The same value for each row</legend>
          {constants.map(({ item, index }, number) => {
            const text = problemAt(item.key ?? 'constant');
            const id = `problem-constant-${number}`;
            return (
              <div key={index}>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="w-full sm:w-[260px]">
                    <FieldSelect
                      label={`Field of value ${number + 1}`}
                      value={item.key}
                      fields={fields}
                      invalid={text && id}
                      onChange={(key) => change(index, { key })}
                    />
                  </div>
                  <div className="w-full sm:w-[260px]">
                    <Input
                      aria-label={`Text of value ${number + 1}`}
                      maxLength={1000}
                      value={textOfArgument(item)}
                      onChange={(event) =>
                        change(index, { argument: event.target.value })
                      }
                    />
                  </div>
                  <Button
                    aria-label={`Remove value ${number + 1}`}
                    onClick={() => edit(items.filter((_, i) => i !== index))}
                  >
                    Remove
                  </Button>
                </div>
                {text && (
                  <p id={id} className="mt-1 text-sm text-no">
                    {text}
                  </p>
                )}
              </div>
            );
          })}
          <Button onClick={() => edit([...items, newItem(null, 'constant')])}>
            Add a value
          </Button>
        </fieldset>
      </fieldset>
      <div className="flex flex-wrap items-center justify-end gap-3">
        {changed && <p className="text-mut">The changes are not saved.</p>}
        <Button
          variant={changed ? 'primary' : 'secondary'}
          busy={busy}
          onClick={() => void save()}
        >
          Save and check
        </Button>
      </div>
    </section>
  );
};
