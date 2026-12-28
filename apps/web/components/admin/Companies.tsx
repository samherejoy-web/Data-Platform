/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { type FormEvent, useState } from 'react';
import { Logo } from '@/components/search/ResultTable';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { useCore } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import { core, sendLogo, textOf } from '@/lib/admin/request';
import type { StaffPageProps } from '@/lib/staff/guard';
import { AdminPage, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { FormError, ReasonAndButtons, useStaffForm } from './StaffForm';

type Company = {
  id: string;
  name: string | null;
  domain: string;
  city: string | null;
  country: string | null;
  relation: string | null;
  parent: string | null;
  logo: string | null;
};
type Signal = { id: number; kind: string; on: string; source: string };
type Review = {
  id: string;
  name: string | null;
  parent_company: string | null;
  parent_domain: string | null;
  candidate_id: string;
  candidate: string | null;
  candidate_domain: string | null;
};
type Source = {
  key: string;
  enabled: boolean;
  daily_budget: number;
  used: number;
  read_until: string | null;
  last_run_at: string | null;
  last_fault: string | null;
};

const RELATIONS = {
  subsidiary: 'Subsidiary',
  branch: 'Branch',
  brand: 'Brand',
  gcc_unit: 'Global centre',
};
const MAX_LOGO_BYTES = 512 * 1024;
const NO_CONTACT = 'Do not write an email address or a phone number here.';

const domainPath = (domain: string) =>
  `/companies?domain=${encodeURIComponent(domain.trim())}`;

const LogoCard = ({
  company,
  onDone,
}: {
  company: Company;
  onDone: () => Promise<unknown>;
}) => {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const run = async (action: () => Promise<unknown>, done: string) => {
    if (busy) return;
    setBusy(true);
    setProblem('');
    try {
      await action();
      await onDone();
      toast.success(done);
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card
      title="Logo"
      description="Your image replaces the image from the data. All companies with this domain use it."
    >
      <div className="flex flex-wrap items-end gap-4">
        <Logo
          key={company.logo}
          name={company.name ?? company.domain}
          logo={company.logo}
        />
        <Field
          label="Image"
          hint="PNG, JPEG, WebP or SVG, 512 KB at most."
          error={problem}
        >
          {(props) => (
            <Input
              {...props}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/svg+xml"
              className="h-auto py-1.5"
              disabled={busy}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (!file) return;
                if (file.size > MAX_LOGO_BYTES)
                  return setProblem('The image is larger than 512 KB.');
                void run(
                  () => sendLogo(company.id, file),
                  'The new logo is active.'
                );
              }}
            />
          )}
        </Field>
        {company.logo && (
          <Button
            busy={busy}
            onClick={() =>
              void run(
                () => core(`/companies/${company.id}/logo`, 'DELETE'),
                'The logo is removed.'
              )
            }
          >
            Remove logo
          </Button>
        )}
      </div>
    </Card>
  );
};

const ParentCard = ({
  company,
  onDone,
}: {
  company: Company;
  onDone: () => Promise<unknown>;
}) => {
  const [undoing, setUndoing] = useState(false);
  const { errors, busy, submit } = useStaffForm(
    async (form, reason) => {
      const domain = String(form.get('parent')).trim();
      const parent = domain
        ? await core<Company>(domainPath(domain)).catch((error) => {
            throw new FormError({ parent: textOf(error) });
          })
        : null;
      await core(`/companies/${company.id}/parent`, 'PUT', {
        parent: parent?.id ?? null,
        relation: parent ? form.get('relation') : null,
        reason,
      });
      return 'The parent company is saved.';
    },
    { onDone }
  );
  return (
    <Card
      title="Parent company"
      description={
        company.parent
          ? `Now: ${company.parent} (${RELATIONS[company.relation as keyof typeof RELATIONS] ?? company.relation})`
          : 'Now: no parent company'
      }
    >
      <form onSubmit={submit} noValidate className="grid gap-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Domain of the parent"
            hint="Leave this empty to remove the parent."
            error={errors.parent}
          >
            {(props) => <Input {...props} name="parent" maxLength={253} />}
          </Field>
          <Field label="Relation">
            {(props) => (
              <Select {...props} name="relation">
                {Object.entries(RELATIONS).map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <ReasonAndButtons
          error={errors.reason}
          hint={NO_CONTACT}
          busy={busy}
          label="Save the parent"
        />
      </form>
      <Button className="mt-3" onClick={() => setUndoing(true)}>
        Undo the last change
      </Button>
      <StaffConfirm
        open={undoing}
        onOpenChange={setUndoing}
        title="Undo the last change of the parent?"
        description="The company gets the parent that it had before."
        confirmLabel="Undo the change"
        reasonRequired
        onConfirm={async (reason) => {
          await core(`/companies/${company.id}/parent/undo`, 'POST', {
            reason,
          });
          await onDone();
          toast.success('The last change is undone.');
        }}
      />
    </Card>
  );
};

const SignalTable = ({ company }: { company: Company }) => {
  const { data, error, isLoading, mutate } = useCore<Signal[]>(
    `/companies/${company.id}/signals`
  );
  const [removing, setRemoving] = useState<Signal | null>(null);
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Signals</h2>
      <DataTable
        label="Signals"
        rows={data ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        empty="No signals"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          {
            key: 'kind',
            header: 'Kind',
            cell: ({ kind }) => kind.replaceAll('_', ' '),
          },
          { key: 'on', header: 'Date' },
          { key: 'source', header: 'Source' },
          {
            key: 'actions',
            header: 'Actions',
            cell: (signal) => (
              <Button onClick={() => setRemoving(signal)}>
                Remove
                <span className="sr-only">{`: ${signal.kind.replaceAll('_', ' ')} ${signal.on}`}</span>
              </Button>
            ),
          },
        ]}
      />
      <StaffConfirm
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        title="Remove this signal?"
        description="Customers do not see it from now."
        confirmLabel="Remove the signal"
        danger
        reasonRequired
        onConfirm={async (reason) => {
          await core(`/signals/${removing!.id}/remove`, 'POST', { reason });
          await mutate();
          toast.success('The signal is removed.');
        }}
      />
    </section>
  );
};

const Reviews = ({ onOpen }: { onOpen: (domain: string) => void }) => {
  const { data, error, isLoading, mutate } = useCore<Review[]>(
    '/company-reviews?limit=100'
  );
  const [linking, setLinking] = useState<Review | null>(null);
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-[17px] font-semibold">Parents to examine</h2>
        <p className="mt-0.5 text-mut">
          The file gave a parent name, and only the name agrees with a company.
        </p>
      </div>
      <DataTable
        label="Parents to examine"
        rows={data ?? []}
        rowKey={({ id, candidate_id }) => `${id} ${candidate_id}`}
        loading={isLoading}
        empty="There is nothing to examine"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          { key: 'name', header: 'Company', wrap: true },
          {
            key: 'parent_company',
            header: 'Parent in the file',
            wrap: true,
            cell: ({ parent_company, parent_domain }) =>
              [parent_company, parent_domain].filter(Boolean).join(' · '),
          },
          {
            key: 'candidate',
            header: 'Company that we found',
            wrap: true,
            cell: ({ candidate, candidate_domain }) =>
              candidate_domain ? (
                <button
                  type="button"
                  className="ui-link text-left"
                  onClick={() => onOpen(candidate_domain)}
                >
                  {`${candidate ?? ''} (${candidate_domain})`}
                </button>
              ) : (
                candidate
              ),
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (review) => (
              <Button onClick={() => setLinking(review)}>
                Link
                <span className="sr-only">{`: ${review.name}`}</span>
              </Button>
            ),
          },
        ]}
      />
      <StaffConfirm
        open={linking !== null}
        onOpenChange={() => setLinking(null)}
        title={`Link ${linking?.name ?? ''} to ${linking?.candidate ?? ''}?`}
        description="The company becomes a subsidiary. You can undo this on its page."
        confirmLabel="Link the companies"
        reasonRequired
        onConfirm={async (reason) => {
          await core(`/companies/${linking!.id}/parent`, 'PUT', {
            parent: linking!.candidate_id,
            relation: 'subsidiary',
            reason,
          });
          await mutate();
          toast.success('The companies are linked.');
        }}
      />
    </section>
  );
};

const Sources = () => {
  const { data, error, isLoading, mutate } =
    useCore<Source[]>('/signal-sources');
  const [changing, setChanging] = useState<Source | null>(null);
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">Signal sources</h2>
      <DataTable
        label="Signal sources"
        rows={data ?? []}
        rowKey={({ key }) => key}
        loading={isLoading}
        empty="No sources"
        error={error && !data && <LoadError error={error} onRetry={mutate} />}
        columns={[
          { key: 'key', header: 'Source' },
          {
            key: 'enabled',
            header: 'State',
            cell: ({ enabled }) => (
              <Badge tone={enabled ? 'success' : 'neutral'}>
                {enabled ? 'On' : 'Off'}
              </Badge>
            ),
          },
          {
            key: 'used',
            header: 'Requests today',
            align: 'end',
            cell: ({ used, daily_budget }) =>
              `${showNumber(used)} of ${showNumber(daily_budget)}`,
          },
          {
            key: 'last_run_at',
            header: 'Last run',
            cell: ({ last_run_at }) =>
              last_run_at ? showTime(last_run_at) : 'Never',
          },
          {
            key: 'last_fault',
            header: 'Last fault',
            wrap: true,
            cell: ({ last_fault }) => last_fault ?? 'None',
          },
          {
            key: 'actions',
            header: 'Actions',
            cell: (source) => (
              <Button onClick={() => setChanging(source)}>
                {source.enabled ? 'Stop' : 'Start'}
                <span className="sr-only">{`: ${source.key}`}</span>
              </Button>
            ),
          },
        ]}
      />
      <StaffConfirm
        open={changing !== null}
        onOpenChange={() => setChanging(null)}
        title={`${changing?.enabled ? 'Stop' : 'Start'} ${changing?.key ?? ''}?`}
        description={
          changing?.enabled
            ? 'We read no new signals from this source.'
            : 'We read new signals from this source each day.'
        }
        confirmLabel={
          changing?.enabled ? 'Stop the source' : 'Start the source'
        }
        reasonRequired
        onConfirm={async (reason) => {
          const { key, enabled, daily_budget } = changing!;
          await core(`/signal-sources/${key}`, 'PUT', {
            enabled: !enabled,
            daily_budget,
            reason,
          });
          await mutate();
          toast.success('The source is changed.');
        }}
      />
    </section>
  );
};

export const Companies = ({ staff }: Pick<StaffPageProps, 'staff'>) => {
  const [text, setText] = useState('');
  const [domain, setDomain] = useState('');
  const { data, error, isLoading, mutate } = useCore<Company>(
    domain ? domainPath(domain) : null
  );
  const company = domain && !error ? data : undefined;
  const open = (next: string) => {
    setText(next);
    setDomain(next);
  };
  return (
    <AdminPage
      title="Companies"
      description="The company groups, the logos and the signals."
    >
      <form
        role="search"
        className="flex max-w-lg items-end gap-2"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          open(text.trim().toLowerCase());
        }}
      >
        <div className="flex-1">
          <Field label="Domain of a company">
            {(props) => (
              <Input
                {...props}
                value={text}
                maxLength={253}
                placeholder="example.com"
                onChange={(event) => setText(event.target.value)}
              />
            )}
          </Field>
        </div>
        <Button type="submit" variant="primary" busy={isLoading}>
          Find
        </Button>
      </form>
      {domain && error && (
        <PageState kind="empty" description={textOf(error)} />
      )}
      {company && (
        <div key={company.id} className="space-y-[18px]">
          <div>
            <h2 className="text-[19px] font-semibold">
              {company.name ?? company.domain}
            </h2>
            <p className="text-mut">
              {[company.domain, company.city, company.country]
                .filter(Boolean)
                .join(' · ')}
            </p>
          </div>
          <div className="grid items-start gap-[18px] xl:grid-cols-2">
            <ParentCard company={company} onDone={() => mutate()} />
            {staff.role === 'superadmin' && (
              <LogoCard company={company} onDone={() => mutate()} />
            )}
          </div>
          <SignalTable company={company} />
        </div>
      )}
      <Reviews onOpen={open} />
      <Sources />
    </AdminPage>
  );
};
