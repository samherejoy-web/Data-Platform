/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { type ReactNode, useState } from 'react';
import useSWR from 'swr';
import { Alert } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import {
  type Gate,
  type GateVersion,
  type Gates,
  changesOfGates,
  countryName,
} from '@/lib/admin/control';
import { useNames } from '@/lib/admin/data';
import { showTime } from '@/lib/admin/format';
import { type RequestError, core, send } from '@/lib/admin/request';
import type { Catalog } from '@/lib/money/api';
import { COUNTRY_CODES } from '@/lib/money/countries';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, Conflict, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { usePages } from './usePages';
import { useUnsaved } from './useUnsaved';

const CLASSES = {
  all: 'Emails and phones',
  email: 'Only emails',
  phone: 'Only phones',
};
// The browser also has names for codes that are no country, for example ZZ.
const isCountry = (code: string) => COUNTRY_CODES.includes(code);
const idOf = ({ country, field_class }: Gate) => `${country} ${field_class}`;

const CodeForm = ({
  label,
  button,
  children,
  onAdd,
}: {
  label: string;
  button: string;
  children?: ReactNode;
  /** Gives an error text, or nothing. */
  onAdd: (code: string, form: FormData) => string | void;
}) => {
  const [error, setError] = useState('');
  return (
    <form
      noValidate
      className="mt-4 flex flex-wrap items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const code = String(form.get('code')).trim().toUpperCase();
        const problem = isCountry(code)
          ? onAdd(code, form)
          : 'Write the code of a country, for example IN.';
        setError(problem || '');
        if (!problem) event.currentTarget.reset();
      }}
    >
      <Field label={label} error={error}>
        {(props) => (
          <Input
            {...props}
            name="code"
            maxLength={2}
            autoComplete="off"
            className="uppercase"
          />
        )}
      </Field>
      {children}
      <Button type="submit">{button}</Button>
    </form>
  );
};

const Editor = ({
  version,
  plans,
  onSaved,
}: {
  version: GateVersion;
  plans: string[];
  onSaved: () => Promise<unknown>;
}) => {
  // A new version of a colleague is a conflict at the save, so it does not come in here.
  const [base] = useState(version);
  const [gates, setGates] = useState<Gates>(base.gates);
  const [asking, setAsking] = useState(false);
  const changes = changesOfGates(base.gates, gates);
  useUnsaved(changes.length > 0);

  return (
    <>
      <Card
        title="Open markets"
        description="We sell persons only of these countries. A person with two countries needs both. Company data without a person is always open."
      >
        <DataTable
          label="Open markets"
          rows={gates.open}
          rowKey={idOf}
          empty="No market is open"
          columns={[
            {
              key: 'country',
              header: 'Country',
              wrap: true,
              cell: ({ country }) => `${countryName(country)} (${country})`,
            },
            {
              key: 'field_class',
              header: 'Contacts',
              cell: ({ field_class }) => CLASSES[field_class],
            },
            {
              key: 'plans',
              header: 'Plans',
              wrap: true,
              cell: ({ plans }) => plans?.join(', ') ?? 'All plans',
            },
            {
              key: 'actions',
              header: 'Actions',
              cell: (gate) => (
                <Button
                  onClick={() =>
                    setGates({
                      ...gates,
                      open: gates.open.filter(
                        (one) => idOf(one) !== idOf(gate)
                      ),
                    })
                  }
                >
                  Close
                  <span className="sr-only">
                    {`: ${countryName(gate.country)}, ${CLASSES[gate.field_class]}`}
                  </span>
                </Button>
              ),
            },
          ]}
        />
        <CodeForm
          label="Country code to open"
          button="Add the market"
          onAdd={(country, form) => {
            const chosen = form.getAll('plan').map(String);
            const gate: Gate = {
              country,
              field_class: form.get('class') as Gate['field_class'],
              plans: chosen.length ? chosen : null,
            };
            if (gates.open.some((one) => idOf(one) === idOf(gate)))
              return 'This market is open. Close it first.';
            setGates({ ...gates, open: [...gates.open, gate] });
          }}
        >
          <Field label="Contacts">
            {(props) => (
              <Select {...props} name="class">
                {Object.entries(CLASSES).map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <fieldset>
            <legend className="mb-1.5 font-medium">
              Only for these plans (none: all plans)
            </legend>
            <div className="flex min-h-9 flex-wrap items-center gap-3">
              {plans.map((plan) => (
                <Checkbox key={plan} name="plan" value={plan} label={plan} />
              ))}
            </div>
          </fieldset>
        </CodeForm>
      </Card>
      <Card
        title="Refused buyers"
        description="A customer with a billing country in this list gets no records."
      >
        <ul className="flex flex-wrap gap-2">
          {gates.refused_buyers.map((code) => (
            <li key={code}>
              <Button
                onClick={() =>
                  setGates({
                    ...gates,
                    refused_buyers: gates.refused_buyers.filter(
                      (one) => one !== code
                    ),
                  })
                }
              >
                <span className="sr-only">Accept buyers in </span>
                {countryName(code)}
                <span aria-hidden="true">×</span>
              </Button>
            </li>
          ))}
        </ul>
        <CodeForm
          label="Country code to refuse"
          button="Refuse the country"
          onAdd={(code) => {
            if (gates.refused_buyers.includes(code))
              return 'This country is in the list.';
            setGates({
              ...gates,
              refused_buyers: [...gates.refused_buyers, code].sort(),
            });
          }}
        />
      </Card>
      {base.id !== version.id && (
        <Conflict thing="the markets" onReload={onSaved} />
      )}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <p role="status" className="text-mut">
          {changes.length ? `${changes.length} changes are not saved.` : ''}
        </p>
        <Button disabled={!changes.length} onClick={() => setGates(base.gates)}>
          Undo the changes
        </Button>
        <Button
          variant="primary"
          disabled={!changes.length}
          onClick={() => setAsking(true)}
        >
          Review the change
        </Button>
      </div>
      <StaffConfirm
        open={asking}
        onOpenChange={setAsking}
        title="Change the markets"
        description={
          <>
            The change works at the next request, also for open exports.{' '}
            {`${changes.join('. ')}.`}
          </>
        }
        confirmLabel="Save the markets"
        reasonRequired
        danger
        onConfirm={async (reason) => {
          await core('/gates', 'POST', { gates, version: base.id, reason });
          await onSaved();
          toast.success('The markets are changed.');
        }}
      />
    </>
  );
};

/** The countries that we sell, and the countries of buyers that we refuse. */
export const Markets = ({ staff }: Pick<StaffPageProps, 'staff'>) => {
  // Each user can read the active plans. The staff list of the versions is only for finance.
  const { data: catalog } = useSWR<Catalog, RequestError>(
    '/api/core/v1/plans',
    (url: string) => send(url)
  );
  const { nameOf } = useNames();
  const { rows, loaded, error, busy, more, loadMore, reload } =
    usePages<GateVersion>('/gates');
  // The editor starts again only after a save or a reload by the person.
  const [round, setRound] = useState(0);
  const active = rows[0];
  const restart = async () => {
    await reload();
    setRound((old) => old + 1);
  };

  return (
    <AdminPage
      title="Markets"
      description="A market that is not in the list is closed."
    >
      {!active ? (
        error ? (
          <LoadError error={error} onRetry={reload} />
        ) : (
          <PageState kind="loading" title="Loading…" />
        )
      ) : staff.role === 'support' ? (
        <Alert status="success">
          <p>
            {`Open: ${active.gates.open.map(({ country }) => countryName(country)).join(', ') || 'none'}. Only compliance staff change the markets.`}
          </p>
        </Alert>
      ) : (
        <Editor
          key={round}
          version={active}
          plans={catalog?.plans.map(({ key }) => key) ?? []}
          onSaved={restart}
        />
      )}
      <section className="space-y-3">
        <h2 className="text-[17px] font-semibold">History</h2>
        <DataTable
          label="History"
          rows={rows}
          rowKey={({ id }) => id}
          loading={busy && !loaded}
          columns={[
            {
              key: 'created_at',
              header: 'Date',
              cell: ({ created_at }) => showTime(created_at),
            },
            {
              key: 'change',
              header: 'Change',
              wrap: true,
              cell: (row) => {
                const before = rows[rows.indexOf(row) + 1];
                if (!before) return more ? 'See the older versions' : 'Start';
                return changesOfGates(before.gates, row.gates).join('. ');
              },
            },
            { key: 'reason', header: 'Reason', wrap: true },
            {
              key: 'created_by',
              header: 'Person',
              wrap: true,
              cell: ({ created_by }) =>
                created_by === 'system' ? 'System' : nameOf(created_by),
            },
          ]}
        />
        {more && (
          <Button busy={busy} onClick={loadMore}>
            Show older versions
          </Button>
        )}
      </section>
    </AdminPage>
  );
};
