import { CheckIcon, XMarkIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import {
  type FormEvent,
  type ReactNode,
  useEffect,
  useId,
  useState,
} from 'react';
import useSWR from 'swr';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { countValues } from '@/lib/search/api';
import {
  CENTRE,
  COMPANY,
  type Entity,
  NO_VALUE,
  type Node,
  type Op,
  type Rule,
  SPECIAL_OPS,
  type SearchField,
  TREE,
  linesOf,
  toFilters,
  valueFault,
} from '@/lib/search/state';
import { useOpText } from './text';

const ONE_VALUE: Op[] = ['before', 'after'];
/** These kinds have no list of values with counts. */
const NOT_COUNTED = ['email', 'phone', 'date', 'decimal'];
const CENTRES = ['in_house', 'service_company'];

const hasList = ({ type, visible }: SearchField) =>
  type === 'boolean' || (visible && !NOT_COUNTED.includes(type));

const Value = ({
  chosen,
  count,
  onClick,
  children,
}: {
  chosen: boolean;
  count?: string;
  onClick: () => void;
  children: ReactNode;
}) => (
  <li>
    <button
      type="button"
      aria-pressed={chosen}
      onClick={onClick}
      className="flex w-full items-center gap-2.5 rounded-[7px] px-2 py-1.5 text-left !-outline-offset-2 hover:bg-p2"
    >
      <span
        aria-hidden="true"
        className={cn(
          'grid size-4 shrink-0 place-items-center rounded-[4px] border',
          chosen ? 'border-act bg-act text-bg' : 'border-lc'
        )}
      >
        {chosen && <CheckIcon className="size-3 stroke-[3]" />}
      </span>
      <span
        className={cn(
          'min-w-0 flex-1 [overflow-wrap:anywhere]',
          chosen && 'font-semibold'
        )}
      >
        {children}
      </span>
      {count && <span className="text-sm tabular-nums text-mut">{count}</span>}
    </button>
  </li>
);

/** The most frequent values of one field. A click adds or removes a value. */
const Values = ({
  teamId,
  entity,
  field,
  others,
  chosen,
  find,
  onToggle,
}: {
  teamId: string;
  entity: Entity;
  field: SearchField;
  others: Node[];
  chosen: string[];
  /** The start of the values to show. */
  find: string;
  onToggle: (value: string) => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const canFind = !['integer', 'boolean'].includes(field.type);
  const wanted = canFind ? find.trim().slice(0, 100) : '';
  const [start, setStart] = useState(wanted);
  useEffect(() => {
    const timer = setTimeout(() => setStart(wanted), 250);
    return () => clearTimeout(timer);
  }, [wanted]);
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
  const found: { value: string; count?: number; exact?: boolean }[] = isYesNo
    ? ['true', 'false'].map(
        (value) => data?.find((item) => item.value === value) ?? { value }
      )
    : (data ?? []);
  // A chosen value always shows, also if it is not frequent.
  const listed = new Set(found.map(({ value }) => value));
  const values = [
    ...chosen.filter((value) => !listed.has(value)).map((value) => ({ value })),
    ...found,
  ] as typeof found;
  return (
    <>
      {error && !isYesNo && (
        <p className="text-sm text-no">{t('search-no-counts')}</p>
      )}
      {data && values.length === 0 && (
        <p className="text-sm text-mut">{t('search-no-values')}</p>
      )}
      <ul
        aria-label={t('search-values-of', { field: field.label })}
        className="max-h-60 overflow-y-auto"
      >
        {values.map(({ value, count, exact }) => (
          <Value
            key={value}
            chosen={chosen.includes(value)}
            onClick={() => onToggle(value)}
            count={
              count === undefined
                ? undefined
                : `${exact ? '' : '~'}${count.toLocaleString(i18n.language)}`
            }
          >
            {isYesNo
              ? value === 'true'
                ? t('search-yes')
                : t('search-no')
              : value}
          </Value>
        ))}
      </ul>
    </>
  );
};

const rangeOf = (rule?: Rule) => [rule?.values[0] ?? '', rule?.values[1] ?? ''];
const isRange = (op: Op) => op === 'between' || ONE_VALUE.includes(op);
// The ends of a range are not values of a list.
const listOf = (rule?: Rule) => (rule && !isRange(rule.op) ? rule.values : []);

/** The condition and the values of one field. */
export const RuleForm = ({
  teamId,
  entity,
  name,
  field,
  rule,
  others,
  instant = false,
  onSave,
  onRemove,
  onCancel,
}: {
  teamId: string;
  entity: Entity;
  /** The key of the field. A special filter has no field. */
  name: string;
  field?: SearchField;
  rule?: Rule;
  /** The other filters. The counts use them. */
  others: Node[];
  /** A click on a value changes the search immediately. */
  instant?: boolean;
  onSave: (rule: Rule) => void;
  /** The last value went away. */
  onRemove?: () => void;
  onCancel?: () => void;
}) => {
  const { t } = useTranslation('common');
  const opText = useOpText();
  const problemId = useId();
  const ops = SPECIAL_OPS[name] ?? field?.operators ?? [];
  const [op, setOp] = useState<Op>(
    rule?.op ?? (ops.includes('is') ? 'is' : (ops[0] ?? 'is'))
  );
  const [values, setValues] = useState(() => listOf(rule));
  const [text, setText] = useState('');
  /** The person used the text to find a value, so it is not a value itself. */
  const [picked, setPicked] = useState(false);
  const [range, setRange] = useState(rangeOf(rule));
  const [exclude, setExclude] = useState(rule?.exclude ?? false);
  const [all, setAll] = useState(rule?.match === 'all');
  const [problem, setProblem] = useState('');

  // A token or a saved view can change the filter outside this form.
  const now = JSON.stringify(rule);
  const [seen, setSeen] = useState(now);
  if (now !== seen) {
    setSeen(now);
    if (rule) setOp(rule.op);
    setValues(listOf(rule));
    setRange(rangeOf(rule));
    setExclude(rule?.exclude ?? false);
    setAll(rule?.match === 'all');
    setProblem('');
  }

  const isPlace = name === COMPANY || name === TREE;
  const isList = op === 'is' && !!field && hasList(field);
  const canWrite =
    !NO_VALUE.includes(op) &&
    !isRange(op) &&
    !isPlace &&
    name !== CENTRE &&
    field?.type !== 'boolean';
  const faults = {
    number: t('search-bad-number'),
    date: t('search-bad-date'),
    range: t('search-bad-range'),
  };

  /** Checks the filter and gives it to the page. */
  const save = (
    more: { values?: string[]; exclude?: boolean; all?: boolean } = {}
  ) => {
    const ends = range.map((value) => value.trim());
    const next = NO_VALUE.includes(op)
      ? []
      : op === 'between'
        ? ends
        : ONE_VALUE.includes(op)
          ? ends.slice(0, 1).filter(Boolean)
          : (more.values ?? values);
    if (!NO_VALUE.includes(op) && !next.some(Boolean))
      return setProblem(t('search-give-value'));
    const fault = valueFault(field?.type, op, next);
    if (fault) return setProblem(faults[fault]);
    // A saved view can have "all" for each kind of field, so an edit keeps it.
    const match =
      (more.all ?? all) && op !== 'between' && !NO_VALUE.includes(op)
        ? 'all'
        : 'any';
    const made: Rule = {
      field: name,
      op,
      values: next,
      exclude: more.exclude ?? exclude,
      match,
    };
    setValues(isRange(op) ? [] : next);
    setProblem('');
    setSeen(JSON.stringify(made));
    onSave(made);
  };

  const change = (next: string[]) => {
    setValues(next);
    setProblem('');
    if (!instant) return;
    if (next.length) save({ values: next });
    else if (rule) {
      setSeen(JSON.stringify(undefined));
      onRemove?.();
    }
  };
  const toggle = (value: string) => {
    setPicked(true);
    change(
      values.includes(value)
        ? values.filter((one) => one !== value)
        : [...values, value]
    );
  };
  const newText = picked ? '' : text.trim();
  const takeText = () => {
    setText('');
    return Array.from(new Set([...values, ...linesOf(newText)]));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    save(canWrite ? { values: takeText() } : {});
  };

  // Each change of a value is in the search already, so only the condition can be different.
  const isSaved = !!rule && rule.op === op;
  const showApply =
    !instant ||
    !!newText ||
    !(isList || name === CENTRE || isPlace) ||
    (values.length > 0 && !!rule && rule.op !== op);

  return (
    <form onSubmit={submit} noValidate className="grid grid-cols-1 gap-2.5">
      {ops.length > 1 && (
        <Select
          aria-label={t('search-condition')}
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
      {isRange(op) && (
        <div className="grid grid-cols-2 gap-2">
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
                  type={field?.type === 'date' ? 'date' : 'text'}
                  inputMode={field?.type === 'date' ? undefined : 'decimal'}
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
      {canWrite && (
        <Textarea
          aria-label={t('search-values')}
          aria-describedby={problem ? problemId : undefined}
          placeholder={isList ? t('filters-find-value') : t('filters-write')}
          rows={Math.min(Math.max(text.split('\n').length, 1), 5)}
          className="resize-none"
          value={text}
          onChange={(event) => {
            setText(event.target.value);
            setPicked(false);
          }}
          onKeyDown={(event) => {
            // Enter also ends a word in some keyboards, for example for Japanese.
            if (event.key !== 'Enter' || event.nativeEvent.isComposing) return;
            event.preventDefault();
            if (!newText) return;
            const next = takeText();
            if (instant) save({ values: next });
            else change(next);
          }}
        />
      )}
      {canWrite && !isList && values.length > 0 && (
        <ul
          aria-label={t('search-values-of', {
            field: field?.label ?? t('search-anywhere'),
          })}
          className="flex flex-wrap gap-1.5"
        >
          {values.map((value) => (
            <li
              key={value}
              className="flex max-w-full items-center rounded-[7px] border border-ln bg-p2 pl-2"
            >
              <span className="min-w-0 truncate">{value}</span>
              <button
                type="button"
                aria-label={t('filters-remove-value', { value })}
                onClick={() => toggle(value)}
                className="rounded-[7px] p-1.5 text-mut !-outline-offset-2 hover:text-ink"
              >
                <XMarkIcon className="size-3.5" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {name === CENTRE && (
        <ul>
          {CENTRES.map((value) => (
            <Value
              key={value}
              chosen={values.includes(value)}
              onClick={() => toggle(value)}
            >
              {value === 'in_house'
                ? t('centre-in-house')
                : t('centre-service')}
            </Value>
          ))}
        </ul>
      )}
      {isList && field && (
        <Values
          teamId={teamId}
          entity={entity}
          field={field}
          others={others}
          chosen={values}
          find={text.split('\n').at(-1) ?? ''}
          onToggle={toggle}
        />
      )}
      {field?.type === 'keyword_list' &&
        !NO_VALUE.includes(op) &&
        !isRange(op) && (
          <Checkbox
            label={t('search-match-all')}
            checked={all}
            onChange={({ target }) => {
              setAll(target.checked);
              if (instant && isSaved) save({ all: target.checked });
            }}
          />
        )}
      <Checkbox
        label={t('search-exclude')}
        checked={exclude}
        onChange={({ target }) => {
          setExclude(target.checked);
          if (instant && isSaved) save({ exclude: target.checked });
        }}
      />
      {problem && (
        <p id={problemId} role="alert" className="text-no">
          {problem}
        </p>
      )}
      {(showApply || onCancel) && (
        <div className="flex flex-wrap justify-end gap-2">
          {onCancel && <Button onClick={onCancel}>{t('cancel')}</Button>}
          {showApply && (
            <Button type="submit" variant="primary">
              {t('search-apply')}
            </Button>
          )}
        </div>
      )}
    </form>
  );
};
