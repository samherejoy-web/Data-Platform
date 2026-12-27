/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useRouter } from 'next/router';
import { type FormEvent, useRef, useState } from 'react';
import useSWR from 'swr';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { reloadCore, useCore, useNames, useStaffData } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import { type PlanVersion, activePlans } from '@/lib/admin/plans';
import { core, staffData, textOf } from '@/lib/admin/request';
import { newKey } from '@/lib/money/api';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, LoadError } from './AdminPage';
import { BounceReports } from './BounceReports';
import { StaffConfirm } from './StaffConfirm';

type Team = { id: string; name: string; slug: string; createdAt: string };
type Status = 'pending' | 'approved' | 'suspended';
type Account = {
  account_id: string;
  status: Status;
  plan: string;
  daily_export_limit: number | null;
};
type Customer = Team & Account;
type Change = {
  id: number;
  account_id: string;
  credits: number;
  ends_at: string | null;
  reason: string;
  status: 'waiting' | 'applied' | 'cancelled' | 'failed';
  requested_by: string;
  created_at: string;
  apply_after: string | null;
  decided_by: string | null;
};

const TONES = {
  pending: 'warning',
  approved: 'success',
  suspended: 'danger',
} as const;
const STATUS = {
  pending: 'Not approved',
  approved: 'Approved',
  suspended: 'Suspended',
};
const CHANGES = {
  waiting: 'Waits',
  applied: 'Done',
  cancelled: 'Cancelled',
  failed: 'Failed',
};
const MIN_REASON = 5;

const query = (ids: string[]) =>
  ids.map((id) => `account=${encodeURIComponent(id)}`).join('&');

const useCustomers = (search: string) =>
  useSWR<Customer[], Error>(`staff:/accounts ${search}`, async () => {
    const teams = await staffData<Team[]>(
      `/accounts?search=${encodeURIComponent(search)}`
    );
    if (!teams.length) return [];
    const accounts = await core<Account[]>(
      `/accounts?${query(teams.map(({ id }) => id))}`
    );
    return teams.map((team, index) => ({ ...team, ...accounts[index] }));
  });

type FormProps = {
  customer: Customer;
  onDone: () => Promise<unknown>;
  onClose: () => void;
};

/** A form in a dialog. Each form needs a reason, and the server gives the other errors. */
const useForm = (
  save: (form: FormData, reason: string) => Promise<string>,
  { onDone, onClose }: FormProps
) => {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const reason = String(form.get('reason')).trim();
    if (reason.length < MIN_REASON) {
      setErrors({ reason: 'Give a reason of 5 characters or more.' });
      return;
    }
    setBusy(true);
    setErrors({});
    try {
      toast.success(await save(form, reason));
      await onDone();
      onClose();
    } catch (error) {
      setErrors(
        error instanceof FormError ? error.fields : { reason: textOf(error) }
      );
    } finally {
      setBusy(false);
    }
  };
  return { errors, busy, submit };
};

class FormError extends Error {
  constructor(readonly fields: Record<string, string>) {
    super('The form is not complete.');
  }
}

const ReasonAndButtons = ({
  error,
  busy,
  label,
  onClose,
}: {
  error?: string;
  busy: boolean;
  label: string;
  onClose: () => void;
}) => (
  <>
    <Field label="Reason" error={error} required>
      {(props) => <Textarea {...props} name="reason" maxLength={500} />}
    </Field>
    <div className="flex justify-end gap-2">
      <Button onClick={onClose}>Cancel</Button>
      <Button type="submit" variant="primary" busy={busy}>
        {label}
      </Button>
    </div>
  </>
);

const SettingsForm = ({
  plans,
  ...props
}: FormProps & { plans: { key: string; name: string }[] }) => {
  const { customer, onClose } = props;
  const { errors, busy, submit } = useForm(async (form, reason) => {
    const limit = String(form.get('limit')).trim();
    if (limit && (!/^\d+$/.test(limit) || Number(limit) > 1_000_000_000))
      throw new FormError({
        limit: 'Write a whole number, or leave this empty.',
      });
    const wanted = {
      status: form.get('status'),
      plan: form.get('plan'),
      daily_export_limit: limit ? Number(limit) : null,
    };
    // The customer can pay for a plan while this form is open. So send only the changes.
    const changes = Object.fromEntries(
      Object.entries(wanted).filter(
        ([name, value]) => value !== customer[name as keyof typeof wanted]
      )
    );
    if (!Object.keys(changes).length)
      throw new FormError({ reason: 'Nothing changed.' });
    await core(`/accounts/${encodeURIComponent(customer.id)}`, 'PATCH', {
      ...changes,
      reason,
    });
    return 'The customer is saved.';
  }, props);
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field
        label="Status"
        hint="A customer without approval has a limit for the first exports."
      >
        {(field) => (
          <Select {...field} name="status" defaultValue={customer.status}>
            {Object.entries(STATUS).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="Plan"
        hint="If the customer pays for a higher plan, that plan comes back at the next payment."
      >
        {(field) => (
          <Select {...field} name="plan" defaultValue={customer.plan}>
            {plans.map(({ key, name }) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="Records each day"
        hint="Empty: the limit of the rates."
        error={errors.limit}
      >
        {(field) => (
          <Input
            {...field}
            name="limit"
            inputMode="numeric"
            defaultValue={customer.daily_export_limit ?? ''}
          />
        )}
      </Field>
      <ReasonAndButtons
        error={errors.reason}
        busy={busy}
        label="Save the customer"
        onClose={onClose}
      />
    </form>
  );
};

const CreditForm = (props: FormProps) => {
  const { customer, onClose } = props;
  // A second try with the same key adds nothing two times.
  const key = useRef(newKey());
  const last = useRef('');
  const { errors, busy, submit } = useForm(async (form, reason) => {
    const text = String(form.get('credits')).trim();
    const credits = /^[+-]?\d{1,10}$/.test(text) ? Number(text) : 0;
    if (!credits || Math.abs(credits) > 1_000_000_000)
      throw new FormError({
        credits: 'Write a whole number. A minus takes credits away.',
      });
    const day = String(form.get('end'));
    const body = {
      credits,
      reason,
      ends_at: day ? `${day}T23:59:59Z` : null,
    };
    // Different values are a different change.
    const now = JSON.stringify(body);
    if (last.current && last.current !== now) key.current = newKey();
    last.current = now;
    const change = await core<Change>(
      `/accounts/${encodeURIComponent(customer.id)}/credits`,
      'POST',
      { ...body, key: key.current }
    );
    await reloadCore('/credit-changes');
    return change.status === 'waiting'
      ? 'The change waits for a second person or for its time.'
      : 'The credits are changed.';
  }, props);
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field
        label="Credits"
        hint="For example 500, or -500 to take credits away."
        error={errors.credits}
        required
      >
        {(field) => <Input {...field} name="credits" autoComplete="off" />}
      </Field>
      <Field label="Last day (UTC)" hint="Empty: the credits have no end.">
        {(field) => <Input {...field} name="end" type="date" />}
      </Field>
      <ReasonAndButtons
        error={errors.reason}
        busy={busy}
        label="Change the credits"
        onClose={onClose}
      />
    </form>
  );
};

const Changes = ({ role, me }: { role: string; me?: string }) => {
  const { data, error, mutate } = useCore<{ rows: Change[] }>(
    '/credit-changes'
  );
  const { nameOf } = useNames();
  const rows = data?.rows ?? [];
  const ids = Array.from(new Set(rows.map(({ account_id }) => account_id)));
  const { data: teams = [] } = useStaffData<Team[]>(
    ids.length ? `/accounts?id=${encodeURIComponent(ids.join())}` : null
  );
  const teamOf = (id: string) =>
    teams.find((team) => team.id === id)?.name ?? id;
  const [deciding, setDeciding] = useState<{
    change: Change;
    action: 'approve' | 'cancel';
  } | null>(null);
  const shown = deciding && {
    credits: showNumber(deciding.change.credits),
    team: teamOf(deciding.change.account_id),
  };

  const waitText = (change: Change) =>
    change.apply_after
      ? `You are the only superadmin, so it starts on ${showTime(change.apply_after)}.`
      : change.requested_by === me
        ? 'A different superadmin must approve it. If there is none now, cancel it and make it again. Then it waits 24 hours.'
        : 'A superadmin must approve it.';

  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Credit changes of staff</h2>
      <DataTable
        label="Credit changes"
        rows={rows}
        rowKey={({ id }) => id}
        loading={!data && !error}
        empty="No changes yet"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          {
            key: 'account_id',
            header: 'Customer',
            wrap: true,
            cell: ({ account_id }) => teamOf(account_id),
          },
          {
            key: 'credits',
            header: 'Credits',
            align: 'end',
            cell: ({ credits }) =>
              `${credits > 0 ? '+' : ''}${showNumber(credits)}`,
          },
          {
            key: 'status',
            header: 'State',
            wrap: true,
            cell: (change) => (
              <span className="block space-y-1">
                <Badge
                  tone={
                    change.status === 'waiting'
                      ? 'warning'
                      : change.status === 'applied'
                        ? 'success'
                        : 'neutral'
                  }
                >
                  {CHANGES[change.status]}
                </Badge>
                {change.status === 'waiting' && (
                  <span className="block text-[13px] text-mut">
                    {waitText(change)}
                  </span>
                )}
              </span>
            ),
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
            cell: (change) =>
              change.status === 'waiting' && (
                <span className="flex gap-2">
                  {role === 'superadmin' && change.requested_by !== me && (
                    <Button
                      onClick={() => setDeciding({ change, action: 'approve' })}
                    >
                      Approve
                      <span className="sr-only">
                        {`: ${teamOf(change.account_id)}`}
                      </span>
                    </Button>
                  )}
                  <Button
                    onClick={() => setDeciding({ change, action: 'cancel' })}
                  >
                    Cancel
                    <span className="sr-only">
                      {`: ${teamOf(change.account_id)}`}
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
          deciding?.action === 'approve'
            ? 'Approve the credit change'
            : 'Cancel the credit change'
        }
        description={
          deciding &&
          `${shown!.credits} credits for ${shown!.team}. Reason: ${deciding.change.reason}`
        }
        confirmLabel={
          deciding?.action === 'approve' ? 'Approve' : 'Cancel the change'
        }
        cancelLabel="Go back"
        danger={deciding?.action === 'cancel'}
        onConfirm={async () => {
          const { change, action } = deciding!;
          try {
            await core(`/credit-changes/${change.id}/${action}`, 'POST');
          } finally {
            await mutate();
          }
          toast.success(
            action === 'approve'
              ? 'The credits are changed.'
              : 'The change is cancelled.'
          );
        }}
      />
    </section>
  );
};

/** The teams, their settings and the credit changes of staff. */
export const Customers = ({ staff }: Pick<StaffPageProps, 'staff'>) => {
  const router = useRouter();
  const search =
    typeof router.query.search === 'string' ? router.query.search : '';
  const { data, error, isLoading, mutate } = useCustomers(search);
  const { data: me } = useStaffData<{ id: string }>('/me');
  const { data: plans } = useCore<{ rows: PlanVersion[] }>('/plans');
  const [editing, setEditing] = useState<{
    customer: Customer;
    form: 'settings' | 'credits';
  } | null>(null);
  const catalog = plans && activePlans(plans.rows)?.catalog;
  const planName = (key: string) =>
    catalog?.plans.find((plan) => plan.key === key)?.name ?? key;
  const form = editing && {
    customer: editing.customer,
    onDone: () => mutate(),
    onClose: () => setEditing(null),
  };

  return (
    <AdminPage
      title="Customers"
      description="The newest 50 teams, or the teams of your search."
    >
      <form
        role="search"
        className="flex max-w-lg items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          const text = String(
            new FormData(event.currentTarget).get('search')
          ).trim();
          void router.replace(
            { pathname: router.pathname, query: text ? { search: text } : {} },
            undefined,
            { shallow: true }
          );
        }}
      >
        <div className="flex-1">
          <Field label="Name, address or ID of a team">
            {(props) => (
              <Input
                {...props}
                key={search}
                name="search"
                type="search"
                maxLength={100}
                defaultValue={search}
              />
            )}
          </Field>
        </div>
        <Button type="submit">Search</Button>
      </form>
      <DataTable
        label="Customers"
        rows={data ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        empty="No team has this name"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          { key: 'name', header: 'Team', wrap: true },
          {
            key: 'status',
            header: 'Status',
            cell: ({ status }) => (
              <Badge tone={TONES[status]}>{STATUS[status]}</Badge>
            ),
          },
          {
            key: 'plan',
            header: 'Plan',
            cell: ({ plan }) => planName(plan),
          },
          {
            key: 'daily_export_limit',
            header: 'Records each day',
            align: 'end',
            cell: ({ daily_export_limit: limit }) =>
              limit === null ? 'From the rates' : showNumber(limit),
          },
          {
            key: 'createdAt',
            header: 'Since',
            cell: ({ createdAt }) => showTime(createdAt),
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (customer) => (
              <span className="flex gap-2">
                {staff.role === 'superadmin' && (
                  <Button
                    disabled={!catalog}
                    onClick={() => setEditing({ customer, form: 'settings' })}
                  >
                    Settings
                    <span className="sr-only">{`: ${customer.name}`}</span>
                  </Button>
                )}
                <Button
                  onClick={() => setEditing({ customer, form: 'credits' })}
                >
                  Credits
                  <span className="sr-only">{`: ${customer.name}`}</span>
                </Button>
              </span>
            ),
          },
        ]}
      />
      <Dialog
        open={editing !== null}
        onOpenChange={() => setEditing(null)}
        title={
          editing?.form === 'settings'
            ? `Settings of ${editing.customer.name}`
            : `Credits of ${editing?.customer.name}`
        }
      >
        {form &&
          (editing.form === 'settings' ? (
            <SettingsForm {...form} plans={catalog?.plans ?? []} />
          ) : (
            <CreditForm {...form} />
          ))}
      </Dialog>
      <BounceReports />
      <Changes role={staff.role} me={me?.id} />
    </AdminPage>
  );
};
