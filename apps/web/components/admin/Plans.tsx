/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useState } from 'react';
import { Alert } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { useCore, useNames } from '@/lib/admin/data';
import { showTime } from '@/lib/admin/format';
import {
  type CatalogForm,
  type ItemForm,
  type PlanVersion,
  activePlans,
  catalogOf,
  changesOfCatalogs,
  formOfCatalog,
  newItem,
} from '@/lib/admin/plans';
import { core } from '@/lib/admin/request';
import type { Catalog } from '@/lib/money/api';
import { AdminPage, Conflict, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { useUnsaved } from './useUnsaved';

type Page = { rows: PlanVersion[]; next_before: number | null };
type TextKey = Exclude<keyof ItemForm, 'id' | 'isNew' | 'forSale'>;

const PLAN_FIELDS: [TextKey, string][] = [
  ['credits', 'Credits each month'],
  ['monthInr', 'Month, INR'],
  ['monthUsd', 'Month, USD'],
  ['yearInr', 'Year, INR'],
  ['yearUsd', 'Year, USD'],
];
const PACK_FIELDS: [TextKey, string][] = [
  ['credits', 'Credits'],
  ['monthInr', 'Price, INR'],
  ['monthUsd', 'Price, USD'],
];

const Items = ({
  kind,
  items,
  errors,
  onChange,
}: {
  kind: 'plan' | 'pack';
  items: ItemForm[];
  errors: Record<string, string>;
  onChange: (items: ItemForm[]) => void;
}) => {
  const change = (id: number, more: Partial<ItemForm>) =>
    onChange(
      items.map((item) => (item.id === id ? { ...item, ...more } : item))
    );
  return (
    <div className="space-y-4">
      {items.map((item, index) => {
        const name = item.name || `New ${kind}`;
        const fields: [TextKey, string][] = [
          ...((item.isNew ? [['key', 'Key']] : []) as [TextKey, string][]),
          ['name', 'Name'],
          ...(kind === 'plan' ? PLAN_FIELDS : PACK_FIELDS),
        ];
        return (
          <fieldset
            key={item.id}
            className="rounded-[10px] border border-ln p-3.5"
          >
            <legend className="px-1 font-semibold">{name}</legend>
            <div className="grid gap-4 sm:grid-cols-3 xl:grid-cols-4">
              {fields.map(([field, label]) => (
                <Field
                  key={field}
                  label={label}
                  error={errors[`${item.id}.${field}`]}
                >
                  {(props) => (
                    <Input
                      {...props}
                      value={item[field]}
                      inputMode={
                        field === 'name' || field === 'key'
                          ? undefined
                          : 'decimal'
                      }
                      maxLength={80}
                      onChange={({ target }) =>
                        change(item.id, { [field]: target.value })
                      }
                    />
                  )}
                </Field>
              ))}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {kind === 'plan' && index > 0 && (
                <Checkbox
                  label="For sale"
                  checked={item.forSale}
                  onChange={({ target }) =>
                    change(item.id, { forSale: target.checked })
                  }
                />
              )}
              {/* Accounts and fields use the key of a plan, so an old plan stays. */}
              {(kind === 'pack' || item.isNew) && (
                <Button
                  onClick={() =>
                    onChange(items.filter(({ id }) => id !== item.id))
                  }
                >
                  Remove
                  <span className="sr-only">{`: ${name}`}</span>
                </Button>
              )}
            </div>
          </fieldset>
        );
      })}
      <Button onClick={() => onChange([...items, newItem()])}>
        {`Add a ${kind}`}
      </Button>
    </div>
  );
};

const Editor = ({
  versions,
  onSaved,
}: {
  versions: PlanVersion[];
  onSaved: () => Promise<unknown>;
}) => {
  // The form starts from the newest version, also if it starts later.
  const [base, setBase] = useState(versions[0]);
  const [form, setForm] = useState<CatalogForm>(() =>
    formOfCatalog(versions[0].catalog)
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [review, setReview] = useState<{
    catalog: Catalog;
    lines: string[];
  } | null>(null);
  const [problem, setProblem] = useState('');
  const { catalog, errors: found } = catalogOf(form);
  const lines = changesOfCatalogs(base.catalog, catalog);
  useUnsaved(lines.length > 0);

  const start = (version: PlanVersion) => {
    setBase(version);
    setForm(formOfCatalog(version.catalog));
    setErrors({});
    setProblem('');
  };

  if (versions[0].id !== base.id && !lines.length) start(versions[0]);

  return (
    <div className="space-y-[18px]">
      {versions[0].id !== base.id && (
        <Conflict thing="the plans" onReload={() => start(versions[0])} />
      )}
      {problem && <Alert status="error">{problem}</Alert>}
      <Card
        title="Plans"
        description="From the lowest to the highest. A plan stays in the list, because customers can have it."
      >
        <Items
          kind="plan"
          items={form.plans}
          errors={errors}
          onChange={(plans) => setForm((old) => ({ ...old, plans }))}
        />
      </Card>
      <Card title="Credit packs">
        <Items
          kind="pack"
          items={form.packs}
          errors={errors}
          onChange={(packs) => setForm((old) => ({ ...old, packs }))}
        />
      </Card>
      <Button
        variant="primary"
        disabled={versions[0].id !== base.id}
        onClick={() => {
          setErrors(found);
          const bad = Object.keys(found).length > 0;
          setProblem(
            bad
              ? 'Correct the marked values.'
              : lines.length
                ? ''
                : 'Nothing is different.'
          );
          if (!bad && lines.length) setReview({ catalog, lines });
        }}
      >
        Review the change
      </Button>
      <StaffConfirm
        open={review !== null}
        onOpenChange={() => setReview(null)}
        title="Change the plans"
        description={review?.lines.map((line) => (
          <span key={line} className="block">
            {line}
          </span>
        ))}
        confirmLabel="Save the plans"
        reasonRequired
        onConfirm={async (reason) => {
          const saved = await core<PlanVersion>('/plans', 'POST', {
            catalog: review!.catalog,
            reason,
          });
          start(saved);
          toast.success('The plans are saved.');
          await onSaved();
        }}
      />
    </div>
  );
};

export const Plans = () => {
  const { data, error, mutate } = useCore<Page>('/plans');
  const { nameOf } = useNames();
  const rows = data?.rows ?? [];
  const active = activePlans(rows);
  return (
    <AdminPage
      title="Plans"
      description="What a customer can buy. The change is active immediately."
    >
      {rows.length ? (
        <>
          <Editor versions={rows} onSaved={() => mutate()} />
          <section className="space-y-3">
            <h2 className="text-[17px] font-semibold">History</h2>
            <DataTable
              label="History"
              rows={rows.map((version, index) => ({
                ...version,
                lines: rows[index + 1]
                  ? changesOfCatalogs(rows[index + 1].catalog, version.catalog)
                  : [],
              }))}
              rowKey={({ id }) => id}
              columns={[
                {
                  key: 'starts_at',
                  header: 'Start',
                  wrap: true,
                  cell: ({ id, starts_at }) => (
                    <span className="block space-y-1">
                      {id === active?.id && (
                        <Badge tone="success">Active</Badge>
                      )}
                      <span className="block">{showTime(starts_at)}</span>
                    </span>
                  ),
                },
                {
                  key: 'lines',
                  header: 'Changes',
                  wrap: true,
                  cell: ({ lines }) =>
                    lines.length
                      ? lines.map((line) => (
                          <span key={line} className="block">
                            {line}
                          </span>
                        ))
                      : '–',
                },
                {
                  key: 'created_by',
                  header: 'Person',
                  wrap: true,
                  cell: ({ created_by }) => nameOf(created_by),
                },
                { key: 'reason', header: 'Reason', wrap: true },
              ]}
            />
          </section>
        </>
      ) : error ? (
        <LoadError error={error} onRetry={mutate} />
      ) : (
        <PageState kind="loading" />
      )}
    </AdminPage>
  );
};
