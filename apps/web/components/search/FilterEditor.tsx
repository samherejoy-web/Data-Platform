import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import { type FormEvent, useEffect, useState } from 'react';
import useSWR from 'swr';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { countValues } from '@/lib/search/api';
import {
  ANYWHERE,
  CENTRE,
  COMPANY,
  type Entity,
  NO_VALUE,
  type Node,
  type Op,
  type Rule,
  type SearchField,
  SPECIAL_OPS,
  TREE,
  linesOf,
  toFilters,
  valueFault,
} from '@/lib/search/state';
import { groupsOf, useOpText } from './text';

const ONE_VALUE: Op[] = ['before', 'after'];
/** These kinds have no list of values with counts. */
const NOT_COUNTED = ['email', 'phone', 'date', 'decimal'];

const hasList = ({ type, visible }: SearchField) =>
  type === 'boolean' || (visible && !NOT_COUNTED.includes(type));

/** The most frequent values of one field. A click adds or removes a value. */
const Values = ({
  teamId,
  entity,
  field,
  others,
  chosen,
  onToggle,
}: {
  teamId: string;
  entity: Entity;
  field: SearchField;
  others: Node[];
  chosen: string[];
  onToggle: (value: string) => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const [find, setFind] = useState('');
  const [start, setStart] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setStart(find.trim()), 250);
    return () => clearTimeout(timer);
  }, [find]);
  // A yes/no field has two values, also without the counts.
  const isYesNo = field.type === 'boolean';
  const { data, error } = useSWR(
    // The service gives no counts for a field that is not visible.
    field.visible && [
      'search-values',
      teamId,
      entity,
      field.key,
      others,
      start,
    ],
    () => countValues(teamId, entity, toFilters(others), field.key, start),
    { keepPreviousData: true }
  );
  const canFind = !['integer', 'boolean'].includes(field.type);
  const selected = new Set(chosen);
  const values:
    | { value: string; count?: number; exact?: boolean }[]
    | undefined = isYesNo
    ? ['true', 'false'].map(
        (value) => data?.find((item) => item.value === value) ?? { value }
      )
    : data;
  return (
    <div className="grid gap-2">
      {canFind && (
        <Input
          aria-label={t('search-find-value')}
          placeholder={t('search-find-value')}
          value={find}
          maxLength={100}
          onChange={(event) => setFind(event.target.value)}
        />
      )}
      {error && !isYesNo && (
        <p className="text-sm text-no">{t('search-no-counts')}</p>
      )}
      {values?.length === 0 && (
        <p className="text-sm text-mut">{t('search-no-values')}</p>
      )}
      <ul
        aria-label={t('search-values-of', { field: field.label })}
        className="max-h-56 overflow-y-auto"
      >
        {values?.map(({ value, count, exact }) => (
          <li key={value}>
            <button
              type="button"
              aria-pressed={selected.has(value)}
              onClick={() => onToggle(value)}
              className={cn(
                'flex w-full items-center gap-3 rounded-[7px] px-2.5 py-1.5 text-left !-outline-offset-2 hover:bg-p2',
                selected.has(value) && 'bg-p2 font-semibold text-act'
              )}
            >
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                {isYesNo
                  ? value === 'true'
                    ? t('search-yes')
                    : t('search-no')
                  : value}
              </span>
              {count !== undefined && (
                <span className="text-sm tabular-nums text-mut">
                  {`${exact ? '' : '~'}${count.toLocaleString(i18n.language)}`}
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
};

const Form = ({
  teamId,
  entity,
  fields,
  rule,
  others,
  onSave,
  onClose,
}: Omit<FilterEditorProps, 'open'>) => {
  const { t } = useTranslation('common');
  const opText = useOpText();
  const [key, setKey] = useState(rule?.field ?? '');
  const [op, setOp] = useState<Op>(rule?.op ?? 'is');
  const [text, setText] = useState((rule?.values ?? []).join('\n'));
  const [range, setRange] = useState([
    rule?.values[0] ?? '',
    rule?.values[1] ?? '',
  ]);
  const [exclude, setExclude] = useState(rule?.exclude ?? false);
  const [all, setAll] = useState(rule?.match === 'all');
  const [problem, setProblem] = useState('');

  const field = fields.find((item) => item.key === key);
  const ops = SPECIAL_OPS[key] ?? field?.operators ?? [];
  const kind = field?.type === 'date' ? 'date' : 'text';
  const lines = linesOf(text);
  const faults = {
    number: t('search-bad-number'),
    date: t('search-bad-date'),
    range: t('search-bad-range'),
  };

  const toggle = (value: string) =>
    setText(
      (lines.includes(value)
        ? lines.filter((line) => line !== value)
        : [...lines, value]
      ).join('\n')
    );

  const selectField = (next: string) => {
    const allowed =
      SPECIAL_OPS[next] ??
      fields.find((item) => item.key === next)?.operators ??
      [];
    setKey(next);
    if (!allowed.includes(op)) setOp(allowed[0] ?? 'is');
    setText('');
    setRange(['', '']);
    setAll(false);
    setProblem('');
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!key) return setProblem(t('search-select-field'));
    const ends = range.map((value) => value.trim());
    const values = NO_VALUE.includes(op)
      ? []
      : op === 'between'
        ? ends
        : ONE_VALUE.includes(op)
          ? ends.slice(0, 1).filter(Boolean)
          : lines;
    if (!NO_VALUE.includes(op) && !values.some(Boolean))
      return setProblem(t('search-give-value'));
    const fault = valueFault(field?.type, op, values);
    if (fault) return setProblem(faults[fault]);
    // A saved view can have "all" for each kind of field, so an edit keeps it.
    const match =
      all && op !== 'between' && !NO_VALUE.includes(op) ? 'all' : 'any';
    onSave({ field: key, op, values, exclude, match });
  };

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field label={t('search-field')}>
        {(props) => (
          <Select
            {...props}
            value={key}
            onChange={(event) => selectField(event.target.value)}
          >
            <option value="">{t('search-select-field')}</option>
            <option value={ANYWHERE}>{t('search-anywhere')}</option>
            <option value={CENTRE}>{t('filter-centre')}</option>
            {/* These come from the details of a company, so only an edit shows them. */}
            {(key === COMPANY || key === TREE) && (
              <option value={key}>
                {key === TREE ? t('filter-company-tree') : t('filter-company')}
              </option>
            )}
            {groupsOf(fields.filter(({ operators }) => operators.length)).map(
              ([group, items]) => (
                <optgroup key={group} label={group}>
                  {items.map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
                </optgroup>
              )
            )}
          </Select>
        )}
      </Field>
      {key && (
        <Field label={t('search-condition')}>
          {(props) => (
            <Select
              {...props}
              value={op}
              onChange={(event) => {
                setOp(event.target.value as Op);
                setProblem('');
              }}
            >
              {ops.map((item) => (
                <option key={item} value={item}>
                  {opText(item)}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
      {key && (op === 'between' || ONE_VALUE.includes(op)) && (
        <div className="grid grid-cols-2 gap-3">
          {(op === 'between' ? [0, 1] : [0]).map((end) => (
            <Field
              key={end}
              label={
                op !== 'between'
                  ? t('search-date')
                  : end === 0
                    ? t('search-from')
                    : t('search-to')
              }
            >
              {(props) => (
                <Input
                  {...props}
                  type={kind}
                  inputMode={kind === 'text' ? 'decimal' : undefined}
                  value={range[end]}
                  onChange={(event) =>
                    setRange(
                      range.map((old, i) =>
                        i === end ? event.target.value : old
                      )
                    )
                  }
                />
              )}
            </Field>
          ))}
        </div>
      )}
      {key &&
        !NO_VALUE.includes(op) &&
        !ONE_VALUE.includes(op) &&
        op !== 'between' && (
          <>
            {key === CENTRE &&
              (['in_house', 'service_company'] as const).map((value) => (
                <Checkbox
                  key={value}
                  label={
                    value === 'in_house'
                      ? t('centre-in-house')
                      : t('centre-service')
                  }
                  checked={lines.includes(value)}
                  onChange={() => toggle(value)}
                />
              ))}
            {field?.type !== 'boolean' &&
              ![CENTRE, COMPANY, TREE].includes(key) && (
                <Field
                  label={t('search-values')}
                  hint={t('search-values-hint')}
                >
                  {(props) => (
                    <Textarea
                      {...props}
                      value={text}
                      onChange={(event) => setText(event.target.value)}
                    />
                  )}
                </Field>
              )}
            {op === 'is' && field && hasList(field) && (
              <Values
                key={field.key}
                teamId={teamId}
                entity={entity}
                field={field}
                others={others}
                chosen={lines}
                onToggle={toggle}
              />
            )}
            {field?.type === 'keyword_list' && (
              <Checkbox
                label={t('search-match-all')}
                checked={all}
                onChange={(event) => setAll(event.target.checked)}
              />
            )}
          </>
        )}
      {key && (
        <Checkbox
          label={t('search-exclude')}
          checked={exclude}
          onChange={(event) => setExclude(event.target.checked)}
        />
      )}
      {problem && (
        <p role="alert" className="text-no">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button type="submit" variant="primary">
          {t('search-apply')}
        </Button>
      </div>
    </form>
  );
};

export type FilterEditorProps = {
  teamId: string;
  entity: Entity;
  fields: SearchField[];
  open: boolean;
  /** The filter to change. Without it, the dialog adds a filter. */
  rule?: Rule;
  /** The other filters. The counts use them. */
  others: Node[];
  onSave: (rule: Rule) => void;
  onClose: () => void;
};

export const FilterEditor = ({ open, ...props }: FilterEditorProps) => {
  const { t } = useTranslation('common');
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => next || props.onClose()}
      title={props.rule ? t('search-edit-filter') : t('search-add-filter')}
      closeLabel={t('close')}
    >
      {/* The dialog removes the form when it closes, so each opening starts new. */}
      <Form {...props} />
    </Dialog>
  );
};
