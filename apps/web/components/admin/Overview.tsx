import type { StaffRole } from '@prisma/client';
import Link from 'next/link';
import type { ReactNode } from 'react';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { areasOf } from '@/lib/admin/areas';
import type { BrandOverview } from '@/lib/admin/brand';
import { useCore } from '@/lib/admin/data';
import type { FieldRow } from '@/lib/admin/fields';
import { showNumber, showTime } from '@/lib/admin/format';
import type { Batch } from '@/lib/admin/imports';
import { type PlanVersion, activePlans } from '@/lib/admin/plans';
import { type RateVersion, stateOfVersions } from '@/lib/admin/rates';
import { AdminPage } from './AdminPage';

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
  '/admin/customers': (
    <State<{ rows: unknown[] }>
      path="/credit-changes?waiting=true"
      text={({ rows }) =>
        rows.length
          ? `${rows.length} credit changes wait`
          : 'No credit change waits'
      }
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

export const Overview = ({ role }: { role: StaffRole }) => (
  <AdminPage title="Overview" description={`Your role: ${role}`}>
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
