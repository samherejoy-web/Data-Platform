import { useTranslation } from 'next-i18next';
import { type FormEvent, useState } from 'react';
import useSWR from 'swr';
import { Alert, PageTitle } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { textOf } from '@/lib/admin/request';
import {
  type Audit,
  type AuditItem,
  LIST_FILES,
  MAX_LIST_BYTES,
  type Report,
  type Share,
  deleteAudit,
  isWorking,
  listAudits,
  readAudit,
  sendAudit,
  startAudit,
} from '@/lib/listAudit';
import { countriesIn } from '@/lib/money/countries';

const POLL_MS = 2000;

const useFieldNames = () => {
  const { t } = useTranslation('common');
  return {
    primary_email: t('audit-field-email'),
    full_name: t('audit-field-full-name'),
    first_name: t('audit-field-first-name'),
    last_name: t('audit-field-last-name'),
    title: t('audit-field-title'),
    country: t('audit-field-country'),
    mobile_phone: t('audit-field-mobile'),
    work_phone: t('audit-field-work-phone'),
    company_name: t('audit-field-company'),
    domain: t('audit-field-domain'),
    website: t('audit-field-website'),
    company_country: t('audit-field-company-country'),
  } as Record<string, string>;
};

const Upload = ({
  teamId,
  onSent,
}: {
  teamId: string;
  onSent: (id: string) => void;
}) => {
  const { t } = useTranslation('common');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const file = new FormData(form).get('file') as File;
    const type = file.name.split('.').pop()?.toLowerCase() ?? '';
    if (!file.size || !LIST_FILES.includes(type))
      return setProblem(t('audit-file-error'));
    if (file.size > MAX_LIST_BYTES) return setProblem(t('audit-file-large'));
    setBusy(true);
    setProblem('');
    try {
      onSent((await sendAudit(teamId, file)).id);
      form.reset();
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title={t('audit-new')} description={t('audit-new-hint')}>
      <form onSubmit={submit} noValidate className="grid gap-3 sm:max-w-lg">
        <Field
          label={t('audit-file')}
          hint={t('audit-file-hint')}
          error={problem}
        >
          {(props) => (
            <Input
              {...props}
              type="file"
              name="file"
              accept={LIST_FILES.map((type) => `.${type}`).join()}
              className="h-auto py-1.5"
            />
          )}
        </Field>
        <Button
          type="submit"
          variant="primary"
          busy={busy}
          className="justify-self-start"
        >
          {t('audit-send')}
        </Button>
      </form>
    </Card>
  );
};

/** The person selects what each column has. Nothing starts before this. */
const Mapping = ({
  teamId,
  audit,
  onStarted,
}: {
  teamId: string;
  audit: Audit;
  onStarted: () => Promise<unknown>;
}) => {
  const { t, i18n } = useTranslation('common');
  const names = useFieldNames();
  const [chosen, setChosen] = useState<Record<number, string>>(() =>
    Object.fromEntries(
      audit.columns.map(({ position, suggested }) => [
        position,
        suggested && suggested in names ? suggested : '',
      ])
    )
  );
  const [country, setCountry] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const used = Object.values(chosen).filter(Boolean);
  const submit = async () => {
    if (new Set(used).size < used.length) return setProblem(t('audit-double'));
    if (
      !used.includes('primary_email') &&
      !used.some((key) => /phone/.test(key))
    )
      return setProblem(t('audit-need-contact'));
    setBusy(true);
    setProblem('');
    try {
      await startAudit(teamId, audit.id, {
        columns: audit.columns
          .filter(({ position }) => chosen[position])
          .map(({ position }) => ({ position, key: chosen[position] })),
        country: country || null,
      });
      await onStarted();
    } catch (error) {
      setProblem(textOf(error));
      setBusy(false);
    }
  };
  return (
    <div className="grid gap-4">
      <p>{t('audit-map-hint')}</p>
      <DataTable
        label={t('audit-columns')}
        rows={audit.columns}
        rowKey={({ position }) => position}
        columns={[
          {
            key: 'header',
            header: t('audit-column'),
            wrap: true,
            cell: ({ header, position }) =>
              header || t('audit-column-number', { number: position + 1 }),
          },
          {
            key: 'fill_rate',
            header: t('audit-filled'),
            align: 'end',
            cell: ({ fill_rate }) =>
              fill_rate.toLocaleString(i18n.language, { style: 'percent' }),
          },
          {
            key: 'field',
            header: t('audit-field'),
            cell: ({ header, position, choices }) => (
              <span className="grid gap-1 py-1">
                <Select
                  aria-label={t('audit-field-of', { header })}
                  className="min-w-[180px]"
                  value={chosen[position]}
                  onChange={(event) =>
                    setChosen({ ...chosen, [position]: event.target.value })
                  }
                >
                  <option value="">{t('audit-ignore')}</option>
                  {Object.entries(names).map(([key, name]) => (
                    <option key={key} value={key}>
                      {name}
                    </option>
                  ))}
                </Select>
                {!chosen[position] && choices.length > 0 && (
                  <span className="text-[13px] text-mut">
                    {t('audit-can-be', {
                      fields: choices
                        .map((key) => names[key])
                        .filter(Boolean)
                        .join(', '),
                    })}
                  </span>
                )}
              </span>
            ),
          },
        ]}
      />
      <div className="sm:max-w-sm">
        <Field label={t('audit-country')} hint={t('audit-country-hint')}>
          {(props) => (
            <Select
              {...props}
              value={country}
              onChange={(event) => setCountry(event.target.value)}
            >
              <option value="">{t('audit-country-unknown')}</option>
              {countriesIn(i18n.language).map(({ code, name }) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      {problem && (
        <p role="alert" className="text-no">
          {problem}
        </p>
      )}
      <Button
        variant="primary"
        busy={busy}
        className="justify-self-start"
        onClick={() => void submit()}
      >
        {t('audit-start')}
      </Button>
    </div>
  );
};

const Numbers = ({
  title,
  rows,
}: {
  title: string;
  rows: [string, string][];
}) => (
  <section>
    <h3 className="font-semibold">{title}</h3>
    <dl className="mt-2 grid gap-1.5">
      {rows.map(([name, value]) => (
        <div
          key={name}
          className="flex justify-between gap-4 border-b border-ln pb-1.5"
        >
          <dt className="text-mut">{name}</dt>
          <dd className="text-right tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  </section>
);

const ReportView = ({ report }: { report: Report }) => {
  const { t, i18n } = useTranslation('common');
  const show = (value: number) => value.toLocaleString(i18n.language);
  const { emails, phones, sample, replacements } = report;
  const share = ({ percent, low, high }: Share) =>
    t('audit-share', {
      percent: show(percent),
      low: show(low),
      high: show(high),
    });
  const small = ({
    count,
    under_five,
  }: {
    count: number | null;
    under_five: boolean;
  }) => (under_five ? t('audit-under-five') : show(count ?? 0));
  return (
    <div className="grid gap-6">
      {report.closed_rows > 0 && (
        <Alert status="error">
          {t('audit-closed', { number: show(report.closed_rows) })}
        </Alert>
      )}
      <div className="grid gap-x-10 gap-y-6 md:grid-cols-2">
        <Numbers
          title={t('audit-emails')}
          rows={[
            [t('audit-rows'), show(report.rows)],
            [t('audit-unreadable'), show(report.unreadable_rows)],
            [t('audit-given'), show(emails.given)],
            [t('audit-missing'), show(emails.missing)],
            [t('audit-bad-form'), show(emails.bad_form)],
            [t('audit-filler'), show(emails.filler)],
            [t('audit-duplicates'), show(emails.duplicates)],
            [t('audit-role'), show(emails.role)],
            [t('audit-free'), show(emails.free)],
            [t('audit-disposable'), show(emails.disposable)],
            [t('audit-no-server'), show(emails.no_mail_server)],
            [t('audit-server-unknown'), show(emails.server_unknown)],
          ]}
        />
        <div className="grid content-start gap-6">
          <Numbers
            title={t('audit-phones')}
            rows={[
              [t('audit-given'), show(phones.given)],
              [t('audit-bad-form'), show(phones.bad_form)],
              [t('audit-damaged'), show(phones.damaged)],
            ]}
          />
          {sample.estimate ? (
            <Numbers
              title={t('audit-estimate', { number: show(sample.answered) })}
              rows={[
                [t('audit-deliverable'), share(sample.estimate.deliverable)],
                [t('audit-risky'), share(sample.estimate.risky)],
                [
                  t('audit-undeliverable'),
                  share(sample.estimate.undeliverable),
                ],
                [t('audit-unknown'), share(sample.estimate.unknown)],
              ]}
            />
          ) : (
            <p className="text-mut">
              {sample.reason === 'too_small'
                ? t('audit-too-small')
                : t('audit-no-estimate')}
            </p>
          )}
          {replacements ? (
            <Numbers
              title={t('audit-replacements')}
              rows={[
                [t('audit-compared'), show(replacements.compared)],
                [t('audit-companies'), small(replacements.companies)],
                [t('audit-replaceable'), small(replacements.replaceable)],
              ]}
            />
          ) : (
            <p className="text-mut">{t('audit-no-compare')}</p>
          )}
        </div>
      </div>
    </div>
  );
};

const Detail = ({
  teamId,
  id,
  onChanged,
}: {
  teamId: string;
  id: string;
  onChanged: () => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const { data, error, mutate } = useSWR(
    ['list-audit', teamId, id],
    () => readAudit(teamId, id),
    {
      refreshInterval: (audit) => (audit && isWorking(audit) ? POLL_MS : 0),
      onSuccess: onChanged,
    }
  );
  const time =
    data &&
    new Date(data.created_at).toLocaleString(i18n.language, {
      dateStyle: 'medium',
      timeStyle: 'short',
    });
  return (
    <Card title={time ? t('audit-of', { time }) : t('list-audit')}>
      <div role="status" className="empty:hidden">
        {data && isWorking(data) && (
          <p>
            {data.status === 'reading'
              ? t('audit-reading')
              : t('audit-running', {
                  percent: data.progress.toLocaleString(i18n.language),
                })}
          </p>
        )}
      </div>
      {error && !data && (
        <PageState
          kind="error"
          description={textOf(error)}
          action={
            <Button onClick={() => void mutate()}>{t('search-retry')}</Button>
          }
        />
      )}
      {data?.status === 'failed' && (
        <Alert status="error">{data.message}</Alert>
      )}
      {data?.status === 'mapping' && (
        <Mapping teamId={teamId} audit={data} onStarted={() => mutate()} />
      )}
      {data?.report && <ReportView report={data.report} />}
    </Card>
  );
};

/** Checks a list of the customer, and says how good it is. */
export const ListAudit = ({ teamId }: { teamId: string }) => {
  const { t, i18n } = useTranslation('common');
  const [open, setOpen] = useState<string | null>(null);
  const [removing, setRemoving] = useState<AuditItem | null>(null);
  const { data, error, isLoading, mutate } = useSWR(
    ['list-audits', teamId],
    () => listAudits(teamId)
  );
  const status = {
    reading: [t('audit-status-reading'), 'neutral'],
    mapping: [t('audit-status-mapping'), 'warning'],
    running: [t('audit-status-running'), 'neutral'],
    done: [t('audit-status-done'), 'success'],
    failed: [t('audit-status-failed'), 'danger'],
  } as const;
  const day = (value: string) =>
    new Date(value).toLocaleString(i18n.language, {
      dateStyle: 'medium',
      timeStyle: 'short',
    });
  return (
    <div className="grid min-w-0 gap-5">
      <PageTitle title={t('list-audit')} />
      <div>
        <h1 className="text-xl font-semibold">{t('list-audit')}</h1>
        <p className="mt-1 max-w-[75ch] text-mut">{t('audit-intro')}</p>
      </div>
      <Upload
        teamId={teamId}
        onSent={(id) => {
          setOpen(id);
          void mutate();
        }}
      />
      {open && (
        <Detail
          key={open}
          teamId={teamId}
          id={open}
          onChanged={() => void mutate()}
        />
      )}
      <DataTable
        label={t('audit-list')}
        rows={data ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        loadingLabel={t('search-loading')}
        error={error && <PageState kind="error" description={textOf(error)} />}
        empty={<PageState kind="empty" title={t('audit-empty')} />}
        columns={[
          {
            key: 'created_at',
            header: t('audit-date'),
            cell: ({ created_at }) => day(created_at),
          },
          {
            key: 'status',
            header: t('status'),
            cell: (row) => (
              <Badge tone={status[row.status][1]}>
                {status[row.status][0]}
              </Badge>
            ),
          },
          {
            key: 'expires_at',
            header: t('audit-expires'),
            cell: ({ expires_at }) => day(expires_at),
          },
          {
            key: 'actions',
            header: t('actions'),
            cell: (row) => (
              <span className="flex gap-2 py-1">
                <Button onClick={() => setOpen(row.id)}>
                  {t('audit-open')}
                  <span className="sr-only">{`: ${day(row.created_at)}`}</span>
                </Button>
                <Button variant="ghost" onClick={() => setRemoving(row)}>
                  {t('delete')}
                  <span className="sr-only">{`: ${day(row.created_at)}`}</span>
                </Button>
              </span>
            ),
          },
        ]}
      />
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={() => setRemoving(null)}
        title={t('audit-delete-title')}
        description={t('audit-delete-text')}
        confirmLabel={t('delete')}
        cancelLabel={t('cancel')}
        danger
        onConfirm={async () => {
          await deleteAudit(teamId, removing!.id);
          if (open === removing!.id) setOpen(null);
          await mutate();
          toast.success(t('audit-deleted'));
        }}
      />
    </div>
  );
};
