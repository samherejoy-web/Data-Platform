import type { StaffRole } from '@prisma/client';
import Link from 'next/link';
import type { ReactNode } from 'react';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { PageState } from '@/components/ui/page-state';
import { areasOf } from '@/lib/admin/areas';
import type { BrandOverview } from '@/lib/admin/brand';
import type { GateVersion, OverviewData } from '@/lib/admin/control';
import { useCore } from '@/lib/admin/data';
import type { FieldRow } from '@/lib/admin/fields';
import { showNumber, showTime } from '@/lib/admin/format';
import type { Batch } from '@/lib/admin/imports';
import { type PlanVersion, activePlans } from '@/lib/admin/plans';
import { type RateVersion, stateOfVersions } from '@/lib/admin/rates';
import { showMoney } from '@/lib/money/api';
import { AdminPage, LoadError } from './AdminPage';
import { Facts } from './Customer';

// The core service counts up to this number.
const MOST_QUEUED = 100_000;

/** Loads the data of one area and shows it as a short text. */
const State = <T,>({
  path,
  text,
}: {
  path: string;
  text: (data: T) => ReactNode;
}) => {
  const { data, error } = useCore<T>(path);
  if (data !== undefined) return <>{text(data)}</>;
  return <>{error ? error.message : 'Loading…'}</>;
};

const states: Record<string, ReactNode> = {
  '/admin/fields': (
    <State<FieldRow[]>
      path="/fields"
      text={(fields) => `${showNumber(fields.length)} active fields`}
    />
  ),
  '/admin/imports': (
    <State<Batch[]>
      path="/imports"
      text={(batches) =>
        batches.length
          ? `Last import: ${showTime(batches[0].created_at)}`
          : 'No imports yet'
      }
    />
  ),
  '/admin/customers': 'The teams, their plans and their credits',
  '/admin/suppression': 'The persons whose records we never sell',
  '/admin/gates': (
    <State<{ rows: GateVersion[] }>
      path="/gates"
      text={({ rows }) =>
        `${showNumber(new Set(rows[0].gates.open.map(({ country }) => country)).size)} open countries`
      }
    />
  ),
  '/admin/jobs': (
    <State<{ rows: unknown[] }>
      path="/jobs?status=failed&limit=1"
      text={({ rows }) => (rows.length ? 'Some jobs failed' : 'No job failed')}
    />
  ),
  '/admin/plans': (
    <State<{ rows: PlanVersion[] }>
      path="/plans"
      text={({ rows }) => {
        const active = activePlans(rows);
        return active ? `Active from ${showTime(active.starts_at)}` : '';
      }}
    />
  ),
  '/admin/rates': (
    <State<RateVersion[]>
      path="/rates"
      text={(versions) => {
        const kinds = stateOfVersions(versions);
        const active = versions.find(({ id }) => kinds[id] === 'active');
        const later = versions.filter(({ id }) => kinds[id] === 'later').length;
        return (
          (active ? `Active from ${showTime(active.starts_at)}` : '') +
          (later ? `. ${later} later.` : '')
        );
      }}
    />
  ),
  '/admin/brand': (
    <State<BrandOverview>
      path="/brand"
      text={({ published, draft }) =>
        `${published.product_name} is published${draft ? '. A draft waits.' : ''}`
      }
    />
  ),
  '/admin/audit': (
    <State<{ rows: { at: string }[] }>
      path="/audit"
      text={({ rows }) =>
        rows.length ? `Last change: ${showTime(rows[0].at)}` : 'No changes yet'
      }
    />
  ),
  '/admin/security': 'Your second factor is active',
};

const minutes = (seconds: number) =>
  seconds < 60
    ? 'less than 1 minute'
    : `${showNumber(Math.floor(seconds / 60))} minutes`;

/** The numbers of the last 30 days. The core service gives only the parts of the role. */
const Numbers = () => {
  const { data, error, mutate } = useCore<OverviewData>(
    '/overview',
    () => 60_000
  );
  if (error && !data) return <LoadError error={error} onRetry={mutate} />;
  if (!data) return <PageState kind="loading" title="Loading…" />;
  const { money, customers, system } = data;
  return (
    <>
      {(money || customers) && (
        <Card title="Last 30 days">
          <Facts
            facts={[
              ...(money?.revenue.length === 0
                ? [['Revenue', 'None'] as [string, string]]
                : []),
              ...(money?.revenue ?? []).map(
                ({ currency, amount }): [string, string] => [
                  `Revenue in ${currency}`,
                  showMoney(amount, currency),
                ]
              ),
              ...(customers
                ? ([
                    ['Active customers', showNumber(customers.active)],
                    ['Credits used', showNumber(customers.credits_used)],
                    [
                      'Complete exports',
                      showNumber(customers.exports_complete),
                    ],
                    ['Stopped exports', showNumber(customers.exports_stopped)],
                    ['Open exports', showNumber(customers.exports_open)],
                    ['Suspended customers', showNumber(customers.suspended)],
                  ] as [string, string][])
                : []),
            ]}
          />
        </Card>
      )}
      {system && (
        <Card title="System">
          <Facts
            facts={[
              ['Failed jobs in 30 days', showNumber(system.jobs_failed)],
              [
                'Jobs that wait or run',
                system.jobs_waiting
                  ? `${showNumber(system.jobs_waiting)}, oldest ${minutes(system.oldest_job_seconds)}`
                  : '0',
              ],
              [
                'Records that wait for the search',
                system.index_queue > MOST_QUEUED
                  ? `more than ${showNumber(MOST_QUEUED)}`
                  : showNumber(system.index_queue),
              ],
              [
                'Search time in the last hour',
                system.searches.p95_ms === null
                  ? 'No search yet'
                  : `${showNumber(system.searches.p95_ms)} ms for 95 of 100`,
              ],
              [
                'Failed searches in the last hour',
                `${showNumber(system.searches.failed)} of ${showNumber(system.searches.count)}`,
              ],
              [
                'Email checks today',
                system.email_checks_stopped_until
                  ? `Stopped until ${showTime(system.email_checks_stopped_until)}`
                  : showNumber(system.email_checks_today),
              ],
            ]}
          />
        </Card>
      )}
    </>
  );
};

export const Overview = ({ role }: { role: StaffRole }) => (
  <AdminPage title="Overview" description={`Your role: ${role}`}>
    {role !== 'compliance' && <Numbers />}
    <div className="grid gap-[18px] sm:grid-cols-2 xl:grid-cols-3">
      {areasOf(role)
        .filter(({ href }) => href in states)
        .map(({ label, href }) => (
          <Card
            key={href}
            title={label}
            footer={
              <Link href={href} className={buttonClass()}>
                {`Open ${label}`}
              </Link>
            }
          >
            {states[href]}
          </Card>
        ))}
    </div>
  </AdminPage>
);
