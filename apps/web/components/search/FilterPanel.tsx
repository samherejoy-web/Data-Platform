import { ChevronRightIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import { type ReactNode, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  ANYWHERE,
  CENTRE,
  COMPANY,
  type Entity,
  type Node,
  type Rule,
  type SearchField,
  TREE,
  isRule,
} from '@/lib/search/state';
import { RuleForm } from './RuleForm';
import { groupsOf } from './text';

const COMMON: Record<Entity, string[]> = {
  person: [
    ...['title', 'seniority', 'department', 'company_name', 'industry'],
    ...['employee_count', 'country', 'city', 'technologies'],
  ],
  company: [
    ...['company_name', 'industry', 'employee_count', 'company_country'],
    ...['company_city', 'founded_year', 'technologies'],
  ],
};

/** The filter to open. A new object opens it again. Without a key, the focus goes to the search box. */
export type FilterTarget = { key?: string };
type Item = { key: string; label: string; field?: SearchField };

const Toggle = ({
  open,
  count,
  strong = false,
  onClick,
  children,
}: {
  open: boolean;
  count: number;
  strong?: boolean;
  onClick: () => void;
  children: ReactNode;
}) => {
  const { t } = useTranslation('common');
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onClick}
      className={cn(
        'flex w-full items-center gap-2 rounded-[7px] px-2 py-2 text-left !-outline-offset-2 hover:bg-p2',
        strong && 'font-semibold'
      )}
    >
      <ChevronRightIcon
        aria-hidden="true"
        className={cn('size-3.5 shrink-0 text-mut', open && 'rotate-90')}
      />
      <span className="min-w-0 flex-1">{children}</span>
      {count > 0 && (
        <span className="rounded-full bg-act px-2 text-[13px] font-semibold tabular-nums text-bg">
          <span aria-hidden="true">{count}</span>
          <span className="sr-only">{t('filters-active', { count })}</span>
        </span>
      )}
    </button>
  );
};

const COLUMNS = 4;

/** Lists side by side. An open filter moves only its own column. A phone has one column. */
const Columns = ({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: ReactNode[];
}) => {
  const size = Math.ceil(children.length / COLUMNS);
  return (
    <div
      role="group"
      aria-label={label}
      className={cn(
        'grid grid-cols-1 items-start gap-x-6 sm:grid-cols-2 lg:grid-cols-4',
        className
      )}
    >
      {Array.from({ length: Math.ceil(children.length / size) }, (_, place) => (
        <ul key={place} className="min-w-0">
          {children.slice(place * size, (place + 1) * size)}
        </ul>
      ))}
    </div>
  );
};

/** All filters in the page. More than one can be open, and a click on a value starts the search. */
export const FilterPanel = ({
  teamId,
  entity,
  fields,
  base,
  filters,
  target,
  onChange,
}: {
  teamId: string;
  entity: Entity;
  fields: SearchField[];
  /** Filters of the page itself. Only the counts use them. */
  base: Node[];
  filters: Node[];
  target?: FilterTarget;
  onChange: (filters: Node[]) => void;
}) => {
  const { t } = useTranslation('common');
  const panel = useRef<HTMLDivElement>(null);
  const [find, setFind] = useState('');
  const [open, setOpen] = useState<string[]>([]);
  const [groups, setGroups] = useState<string[]>([]);
  /** The fields with an empty form for one more condition. */
  const [more, setMore] = useState<string[]>([]);
  const [goTo, setGoTo] = useState<FilterTarget>();

  const flip = (list: string[], key: string) =>
    list.includes(key) ? list.filter((one) => one !== key) : [...list, key];
  const add = (list: string[], key: string) =>
    list.includes(key) ? list : [...list, key];

  const usable = fields.filter(({ operators }) => operators.length);
  const itemOf = (field: SearchField): Item => ({
    key: field.key,
    label: field.label,
    field,
  });
  const rulesOf = (key: string) =>
    filters.flatMap((node, index) =>
      isRule(node) && node.field === key ? [{ rule: node, index }] : []
    );
  const common: Item[] = [
    { key: ANYWHERE, label: t('search-anywhere') },
    ...COMMON[entity].flatMap((key) =>
      usable.filter((field) => field.key === key).map(itemOf)
    ),
    { key: CENTRE, label: t('filter-centre') },
    // These come from the details of a company, so the panel shows them only in use.
    ...[
      { key: COMPANY, label: t('filter-company') },
      { key: TREE, label: t('filter-company-tree') },
    ].filter(({ key }) => rulesOf(key).length),
  ];
  const isCommon = new Set(common.map(({ key }) => key));
  const rest = groupsOf(usable.filter(({ key }) => !isCommon.has(key)));
  const word = find.trim().toLowerCase();
  const found = word
    ? [...common, ...rest.flatMap(([, items]) => items.map(itemOf))]
        .filter(({ label }) => label.toLowerCase().includes(word))
        // A name that starts with the text comes first.
        .sort(
          (a, b) =>
            Number(b.label.toLowerCase().startsWith(word)) -
            Number(a.label.toLowerCase().startsWith(word))
        )
    : [];

  const [seen, setSeen] = useState(target);
  if (target !== seen) {
    setSeen(target);
    setGoTo(target);
    setFind('');
    const { key } = target ?? {};
    const group = rest.find(([, items]) =>
      items.some((item) => item.key === key)
    );
    if (key) setOpen((old) => add(old, key));
    if (group) setGroups((old) => add(old, group[0]));
  }
  useEffect(() => {
    if (!goTo) return;
    const place = goTo.key
      ? panel.current?.querySelector(`[data-field="${goTo.key}"]`)
      : panel.current;
    const control =
      place?.querySelector<HTMLElement>(
        'textarea, input:not([type=checkbox])'
      ) ?? place?.querySelector<HTMLElement>('select, button');
    control?.focus({ preventScroll: true });
    (goTo.key ? place : control)?.scrollIntoView({ block: 'nearest' });
  }, [goTo]);

  const section = ({ key, label, field }: Item) => {
    const rules = rulesOf(key);
    const isOpen = open.includes(key);
    const hasEmpty = rules.length === 0 || more.includes(key);
    const forms: { rule?: Rule; index: number }[] = [
      ...rules,
      ...(hasEmpty ? [{ index: filters.length }] : []),
    ];
    return (
      <li key={key} data-field={key}>
        <Toggle
          open={isOpen}
          count={rules.length}
          onClick={() => setOpen(flip(open, key))}
        >
          {label}
        </Toggle>
        {isOpen && (
          <div
            role="group"
            aria-label={label}
            className="grid grid-cols-1 gap-3 pb-3 pl-7 pr-2 pt-1"
          >
            {forms.map(({ rule, index }, place) => (
              <div
                // An empty form keeps its place, and its focus, when it becomes a filter.
                key={place}
                className={cn(place > 0 && 'border-t border-ln pt-3')}
              >
                <RuleForm
                  instant
                  teamId={teamId}
                  entity={entity}
                  name={key}
                  field={field}
                  rule={rule}
                  others={[...base, ...filters.filter((_, i) => i !== index)]}
                  onSave={(next) => {
                    if (!rule) setMore(more.filter((one) => one !== key));
                    onChange(
                      rule
                        ? filters.map((node, i) => (i === index ? next : node))
                        : [...filters, next]
                    );
                  }}
                  onRemove={() =>
                    onChange(filters.filter((_, i) => i !== index))
                  }
                />
              </div>
            ))}
            {!hasEmpty && field && (
              <Button
                variant="ghost"
                className="justify-self-start"
                onClick={() => setMore([...more, key])}
              >
                {t('filters-more')}
              </Button>
            )}
          </div>
        )}
      </li>
    );
  };

  return (
    <div ref={panel} className="grid grid-cols-1 gap-3">
      <Input
        type="search"
        className="sm:max-w-sm"
        aria-label={t('filters-find')}
        placeholder={t('filters-find')}
        value={find}
        onChange={(event) => setFind(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Enter' || !found[0]) return;
          event.preventDefault();
          setOpen(add(open, found[0].key));
          setGoTo({ key: found[0].key });
        }}
      />
      {word ? (
        found.length ? (
          <Columns label={t('filters-found')}>{found.map(section)}</Columns>
        ) : (
          <p role="status" className="px-2 text-mut">
            {t('filters-none')}
          </p>
        )
      ) : (
        <>
          <Columns label={t('filters-common')}>{common.map(section)}</Columns>
          <Columns label={t('filters-all')} className="border-t border-ln pt-3">
            {rest.map(([group, items]) => (
              <li key={group}>
                <Toggle
                  strong
                  open={groups.includes(group)}
                  count={items.reduce(
                    (sum, { key }) => sum + rulesOf(key).length,
                    0
                  )}
                  onClick={() => setGroups(flip(groups, group))}
                >
                  {group}
                </Toggle>
                {groups.includes(group) && (
                  <ul aria-label={group} className="pl-3">
                    {items.map((item) => section(itemOf(item)))}
                  </ul>
                )}
              </li>
            ))}
          </Columns>
        </>
      )}
    </div>
  );
};
