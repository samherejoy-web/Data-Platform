import { useTranslation } from 'next-i18next';
import { type ReactNode, useState } from 'react';
import useSWR from 'swr';
import useSWRInfinite from 'swr/infinite';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { PageState } from '@/components/ui/page-state';
import { textOf } from '@/lib/admin/request';
import {
  type SearchRow,
  type TreeCompany,
  readRecord,
  readSignals,
  readTree,
} from '@/lib/search/api';
import {
  COMPANY,
  type Entity,
  type Rule,
  type SearchField,
  TREE,
  safeUrl,
} from '@/lib/search/state';
import { groupsOf } from './text';

const ruleOf = (field: string, id: string): Rule => ({
  field,
  op: 'is',
  values: [id],
  exclude: false,
  match: 'any',
});

const Section = ({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) => (
  <section className="grid gap-2 border-t border-ln pt-4">
    <h3 className="font-semibold">{title}</h3>
    {children}
  </section>
);

const useRelation = () => {
  const { t } = useTranslation('common');
  const texts: Record<string, string> = {
    subsidiary: t('relation-subsidiary'),
    branch: t('relation-branch'),
    brand: t('relation-brand'),
    gcc_unit: t('relation-centre'),
  };
  return (relation: string | null) =>
    relation ? (texts[relation] ?? relation) : null;
};

const useSignalText = () => {
  const { t } = useTranslation('common');
  return (kind: string) => {
    const text = kind.replaceAll('_', ' ');
    return text ? text[0].toUpperCase() + text.slice(1) : t('signals');
  };
};

/** The group of a company, with a search for the unit, its branch or the full group. */
const Group = ({
  teamId,
  company,
  onCompany,
  onFilter,
}: {
  teamId: string;
  company: string;
  onCompany: (id: string) => void;
  onFilter: (rule: Rule) => void;
}) => {
  const { t } = useTranslation('common');
  const relationOf = useRelation();
  const { data, error, size, setSize } = useSWRInfinite(
    (index: number, last: Awaited<ReturnType<typeof readTree>> | null) =>
      last && !last.next_after
        ? null
        : ['company-tree', teamId, company, index ? last?.next_after : null],
    ([, team, id, after]) => readTree(team, id, after ?? undefined)
  );
  if (error) return <p className="text-no">{textOf(error)}</p>;
  if (!data) return <p role="status">{t('search-loading')}</p>;
  const [first] = data;
  // The top of the group is first.
  const above = [...first.above].reverse();
  const below = data.flatMap((page) => page.below);
  const top = above[0] ?? first.company;
  const line = (one: TreeCompany, isCurrent: boolean) => {
    const place = [one.city, one.country].filter(Boolean).join(', ');
    return (
      <span className="grid">
        {isCurrent ? (
          <span aria-current="true" className="font-semibold">
            {one.name ?? t('search-empty-value')}
          </span>
        ) : (
          <button
            type="button"
            onClick={() => onCompany(one.id)}
            className="ui-link justify-self-start text-left [overflow-wrap:anywhere]"
          >
            {one.name ?? t('search-empty-value')}
          </button>
        )}
        <span className="text-sm text-mut">
          {[relationOf(one.relation), place].filter(Boolean).join(' · ')}
        </span>
      </span>
    );
  };
  return (
    <Section title={t('company-group')}>
      {above.length || below.length ? (
        <ul aria-label={t('company-group')} className="grid gap-2">
          {above.map((one, index) => (
            <li key={one.id} style={{ paddingLeft: Math.min(index, 5) * 14 }}>
              {line(one, false)}
            </li>
          ))}
          <li style={{ paddingLeft: Math.min(above.length, 5) * 14 }}>
            {line(first.company, true)}
          </li>
          {below.map((one) => (
            <li
              key={one.id}
              style={{ paddingLeft: Math.min(above.length + 1, 6) * 14 }}
            >
              {line(one, false)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-mut">{t('company-group-none')}</p>
      )}
      {data[data.length - 1].next_after && (
        <Button
          className="justify-self-start"
          onClick={() => void setSize(size + 1)}
        >
          {t('show-more')}
        </Button>
      )}
      <p id="group-search" className="mt-1 text-mut">
        {t('company-group-search')}
      </p>
      <div
        role="group"
        aria-labelledby="group-search"
        className="flex flex-wrap gap-2"
      >
        <Button onClick={() => onFilter(ruleOf(COMPANY, company))}>
          {t('group-this-unit')}
        </Button>
        <Button onClick={() => onFilter(ruleOf(TREE, company))}>
          {t('group-this-branch')}
        </Button>
        <Button onClick={() => onFilter(ruleOf(TREE, top.id))}>
          {t('group-everything')}
        </Button>
      </div>
    </Section>
  );
};

const Signals = ({ teamId, company }: { teamId: string; company: string }) => {
  const { t, i18n } = useTranslation('common');
  const signalText = useSignalText();
  const { data, error } = useSWR(['signals', teamId, company], () =>
    readSignals(teamId, company)
  );
  return (
    <Section title={t('signals')}>
      {error && <p className="text-no">{textOf(error)}</p>}
      {data?.length === 0 && <p className="text-mut">{t('signals-none')}</p>}
      <ul className="grid gap-1.5">
        {data?.map(({ kind, on }) => (
          <li key={`${kind} ${on}`} className="flex flex-wrap gap-2">
            <Badge>{signalText(kind)}</Badge>
            <span className="text-mut">
              {new Date(`${on}T00:00:00Z`).toLocaleDateString(i18n.language, {
                dateStyle: 'medium',
                timeZone: 'UTC',
              })}
            </span>
          </li>
        ))}
      </ul>
    </Section>
  );
};

type Shown = { entity: Entity; id: string };

const Content = ({
  teamId,
  shown,
  fields,
  onShow,
  onFilter,
}: {
  teamId: string;
  shown: Shown;
  fields: SearchField[];
  onShow: (next: Shown) => void;
  onFilter: (rule: Rule) => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const { data, error, mutate } = useSWR(
    ['record', teamId, shown.entity, shown.id],
    () => readRecord(teamId, shown.entity, shown.id)
  );
  if (error)
    return (
      <PageState
        kind="error"
        title={t('details-failed')}
        description={textOf(error)}
        action={
          <Button onClick={() => void mutate()}>{t('search-retry')}</Button>
        }
      />
    );
  if (!data) return <PageState kind="loading" title={t('search-loading')} />;
  const textOfValue = (field: SearchField): ReactNode => {
    const value = data.values[field.key];
    if (Array.isArray(value)) return value.map(String).join(', ');
    if (typeof value === 'boolean')
      return value ? t('search-yes') : t('search-no');
    const href = field.type === 'url' && safeUrl(value);
    if (href)
      return (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-link"
        >
          {String(value).replace(/^https?:\/\/(www\.)?/i, '')}
        </a>
      );
    if (typeof value === 'number' && !field.key.includes('year'))
      return value.toLocaleString(i18n.language);
    return String(value);
  };
  const filled = fields.filter(({ key }) => {
    const value = data.values[key];
    return Array.isArray(value)
      ? value.length > 0
      : value !== undefined && value !== null && value !== '';
  });
  const company = shown.entity === 'company' ? shown.id : data.company_id;
  return (
    <div className="grid gap-4">
      {shown.entity === 'person' && data.company_id && (
        <Button
          className="justify-self-start"
          onClick={() =>
            onShow({ entity: 'company', id: data.company_id as string })
          }
        >
          {t('details-company')}
        </Button>
      )}
      {groupsOf(filled).map(([group, items]) => (
        <Section key={group} title={group}>
          <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-[170px_1fr]">
            {items.map((field) => (
              <div key={field.key} className="contents">
                <dt className="text-mut max-sm:mt-1.5">{field.label}</dt>
                <dd className="min-w-0 select-text [overflow-wrap:anywhere]">
                  {textOfValue(field)}
                </dd>
              </div>
            ))}
          </dl>
        </Section>
      ))}
      {company && (
        <>
          <Group
            key={company}
            teamId={teamId}
            company={company}
            onCompany={(id) => onShow({ entity: 'company', id })}
            onFilter={onFilter}
          />
          <Signals teamId={teamId} company={company} />
        </>
      )}
    </div>
  );
};

/** All values of one record, its company group and its signals. */
export const DetailsPanel = ({
  teamId,
  entity,
  row,
  fields,
  onClose,
  onFilter,
}: {
  teamId: string;
  entity: Entity;
  row: SearchRow | null;
  fields: SearchField[];
  onClose: () => void;
  onFilter: (rule: Rule) => void;
}) => {
  const { t } = useTranslation('common');
  /** A company that the person opened from the panel. */
  const [other, setOther] = useState<{ from: string; shown: Shown } | null>(
    null
  );
  const shown =
    row && (other?.from === row.id ? other.shown : { entity, id: row.id });
  return (
    <Dialog
      open={row !== null}
      onOpenChange={(open) => {
        if (open) return;
        setOther(null);
        onClose();
      }}
      title={
        shown?.entity === 'company' ? t('details-company') : t('details-person')
      }
      placement="end"
      closeLabel={t('close')}
    >
      {row && shown && (
        <Content
          teamId={teamId}
          shown={shown}
          fields={
            shown.entity === 'company'
              ? fields.filter((field) => field.entity === 'company')
              : fields
          }
          onShow={(next) => setOther({ from: row.id, shown: next })}
          onFilter={(rule) => {
            setOther(null);
            onFilter(rule);
          }}
        />
      )}
    </Dialog>
  );
};
