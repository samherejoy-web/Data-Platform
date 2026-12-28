/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import Link from 'next/link';
import { useRouter } from 'next/router';
import { useState } from 'react';
import { mutate as keep } from 'swr';
import { Badge } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { PageState } from '@/components/ui/page-state';
import type { CustomerDetail, OpenView } from '@/lib/admin/control';
import { useCore } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import { core } from '@/lib/admin/request';
import { showMoney } from '@/lib/money/api';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, LoadError } from './AdminPage';
import { STATUS, TONES } from './Customers';
import { StaffConfirm } from './StaffConfirm';

export type TeamOfPage = { id: string; name: string; slug: string };

export const Facts = ({ facts }: { facts: [string, string][] }) => (
  <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
    {facts.map(([name, value]) => (
      <div key={name}>
        <dt className="text-sm text-mut">{name}</dt>
        <dd className="text-lg font-semibold tabular-nums">{value}</dd>
      </div>
    ))}
  </dl>
);

const Tables = ({ data }: { data: CustomerDetail }) => (
  <>
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Last exports</h2>
      <DataTable
        label="Last exports"
        rows={data.exports}
        rowKey={({ id }) => id}
        empty="No exports yet"
        columns={[
          {
            key: 'created_at',
            header: 'Date',
            cell: ({ created_at }) => showTime(created_at),
          },
          { key: 'entity', header: 'Records of' },
          {
            key: 'total',
            header: 'Records',
            align: 'end',
            cell: ({ total }) => showNumber(total),
          },
          { key: 'format', header: 'Format' },
          {
            key: 'status',
            header: 'State',
            cell: ({ status, outcome }) =>
              status === 'done' ? outcome : 'in work',
          },
          { key: 'fault', header: 'Fault', cell: ({ fault }) => fault ?? '–' },
        ]}
      />
    </section>
    {data.payments && (
      <section className="space-y-3">
        <h2 className="text-[17px] font-semibold">Last payments</h2>
        <DataTable
          label="Last payments"
          rows={data.payments}
          rowKey={({ id }) => id}
          empty="No payments yet"
          columns={[
            {
              key: 'paid_at',
              header: 'Date',
              cell: ({ paid_at }) => showTime(paid_at),
            },
            { key: 'item', header: 'For', wrap: true },
            {
              key: 'amount',
              header: 'Amount',
              align: 'end',
              cell: ({ amount, currency }) => showMoney(amount, currency),
            },
            {
              key: 'reversed',
              header: 'Returned',
              align: 'end',
              cell: ({ reversed, currency }) => showMoney(reversed, currency),
            },
          ]}
        />
      </section>
    )}
  </>
);

/** One customer: the settings, the credits, and the last exports and payments. */
export const Customer = ({
  staff,
  team,
}: Pick<StaffPageProps, 'staff'> & { team: TeamOfPage }) => {
  const router = useRouter();
  const path = `/accounts/${encodeURIComponent(team.id)}`;
  const { data, error, mutate } = useCore<CustomerDetail>(path);
  const [asking, setAsking] = useState(false);
  const canView = ['superadmin', 'support'].includes(staff.role);

  return (
    <AdminPage
      title={team.name}
      description={`Address: ${team.slug}. ID: ${team.id}`}
      action={
        <span className="flex flex-wrap gap-2">
          <Link href="/admin/customers" className={buttonClass()}>
            All customers
          </Link>
          {canView && (
            <Button variant="primary" onClick={() => setAsking(true)}>
              View as this customer
            </Button>
          )}
        </span>
      }
    >
      {error && !data ? (
        <LoadError error={error} onRetry={mutate} />
      ) : !data ? (
        <PageState kind="loading" title="Loading…" />
      ) : (
        <>
          <Card title="State">
            <div className="space-y-4">
              <Badge tone={TONES[data.account.status]}>
                {STATUS[data.account.status]}
              </Badge>
              <Facts
                facts={[
                  ['Plan', data.account.plan],
                  ['Credits available', showNumber(data.credits.available)],
                  ['Credits held by exports', showNumber(data.credits.held)],
                  ['Credits used in 30 days', showNumber(data.used_30_days)],
                  [
                    'Last use in 30 days',
                    data.last_use ? showTime(data.last_use) : 'None',
                  ],
                  [
                    'Records each day',
                    data.account.daily_export_limit === null
                      ? 'From the rates'
                      : showNumber(data.account.daily_export_limit),
                  ],
                ]}
              />
            </div>
          </Card>
          <Tables data={data} />
        </>
      )}
      <StaffConfirm
        open={asking}
        onOpenChange={setAsking}
        title={`View as ${team.name}`}
        description="You see the pages of this customer for 30 minutes. You cannot change something, spend credits or read contacts. The audit log keeps the start and the reason."
        confirmLabel="Start the view"
        reasonRequired
        onConfirm={async (reason) => {
          const view = `${path}/view`;
          const opened = await core<OpenView>(view, 'POST', { reason });
          // The page can remember that the view was not open, and it does not always ask again.
          await keep(view, opened, { revalidate: false });
          await router.push(
            `/admin/customers/${encodeURIComponent(team.id)}/view`
          );
        }}
      />
    </AdminPage>
  );
};
