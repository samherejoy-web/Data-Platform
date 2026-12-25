/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useEffect, useRef, useState } from 'react';
import { Alert } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { useCore, useNames } from '@/lib/admin/data';
import { showNumber, showTime } from '@/lib/admin/format';
import {
  type Exception,
  type RateCard,
  type RateForm,
  type RateVersion,
  activeOf,
  cardOf,
  changesOfCards,
  formOf,
  planOf,
  rates,
  stateOfVersions,
} from '@/lib/admin/rates';
import { core, textOf } from '@/lib/admin/request';
import { AdminPage, Conflict, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { useUnsaved } from './useUnsaved';

const nothing = { emails: 0, mobiles: 0, other_phones: 0, companies: 0 };
const MOBILE = '1,000 records with a mobile phone';
const examples = [
  { name: '1,000 records with an email', counts: { emails: 1000 } },
  { name: MOBILE, counts: { emails: 1000, mobiles: 1000 } },
  {
    name: '1,000 records with a different phone',
    counts: { other_phones: 1000 },
  },
  { name: '1,000 companies', counts: { companies: 1000 } },
];

type Cost = { active_credits: number; new_credits: number };

const costsOf = (card: RateCard, plan: string) =>
  Promise.all(
    examples.map(({ counts }) =>
      core<Cost>('/rates/preview', 'POST', {
        card,
        plan,
        ...nothing,
        ...counts,
      })
    )
  );

const loadVersions = () => core<RateVersion[]>('/rates');

/** True if the two lists have the same versions. A version never changes, so its ID is enough. */
const sameVersions = (a: RateVersion[], b: RateVersion[]) =>
  a.map(({ id }) => id).join() === b.map(({ id }) => id).join();

const ExampleCosts = ({
  form,
  active,
}: {
  form: RateForm;
  active: RateCard;
}) => {
  const [plan, setPlan] = useState('free');
  const [costs, setCosts] = useState<Cost[] | null>(null);
  const [failed, setFailed] = useState('');
  const { card } = cardOf(form);
  // A text, so that the same card does not ask again.
  const text = card && JSON.stringify(card);
  const plans = Array.from(
    new Set(['free', ...Object.keys(card?.plans ?? active.plans)])
  );
  const shownPlan = plans.includes(plan) ? plan : 'free';

  useEffect(() => {
    if (!text) {
      setCosts(null);
      return;
    }
    let old = false;
    const timer = setTimeout(async () => {
      try {
        const result = await costsOf(JSON.parse(text), shownPlan);
        if (old) return;
        setCosts(result);
        setFailed('');
      } catch (error) {
        if (old) return;
        setCosts(null);
        setFailed(textOf(error));
      }
    }, 300);
    return () => {
      old = true;
      clearTimeout(timer);
    };
  }, [text, shownPlan]);

  const show = (index: number, name: keyof Cost) => {
    const cost = costs?.[index];
    return cost ? showNumber(cost[name]) : '–';
  };

  return (
    <Card title="Example cost" description="In credits. Nothing is saved yet.">
      {plans.length > 1 && (
        <div className="mb-4 max-w-xs">
          <Field label="For a customer with">
            {(props) => (
              <Select
                {...props}
                value={shownPlan}
                onChange={(event) => setPlan(event.target.value)}
              >
                {plans.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </Select>
            )}
          </Field>
        </div>
      )}
      <DataTable
        label="Example cost"
        rows={examples.map(({ name }, index) => ({ name, index }))}
        rowKey={({ name }) => name}
        columns={[
          { key: 'name', header: 'Example', wrap: true },
          {
            key: 'now',
            header: 'Now',
            align: 'end',
            cell: ({ index }) => show(index, 'active_credits'),
          },
          {
            key: 'new',
            header: 'New',
            align: 'end',
            cell: ({ index }) => show(index, 'new_credits'),
          },
        ]}
      />
      {failed && (
        <p role="status" className="mt-3 text-no">
          {failed}
        </p>
      )}
    </Card>
  );
};

const Exceptions = ({
  list,
  errors,
  onChange,
}: {
  list: Exception[];
  errors: Record<string, string>;
  onChange: (list: Exception[]) => void;
}) => {
  const add = useRef<HTMLButtonElement>(null);
  const set = (id: number, change: Partial<Exception>) =>
    onChange(
      list.map((item) => (item.id === id ? { ...item, ...change } : item))
    );
  return (
    <Card
      title="Exceptions"
      description="An amount that is different for one plan."
    >
      <ul className="space-y-4">
        {list.map(({ id, plan, rate, amount }) => (
          <li
            key={id}
            className="grid items-start gap-3 border-b border-ln pb-4 sm:grid-cols-[1fr_1.5fr_1fr_auto]"
          >
            <Field label="Plan" error={errors[`${id}.plan`]}>
              {(props) => (
                <Input
                  {...props}
                  value={plan}
                  autoCapitalize="none"
                  spellCheck={false}
                  onChange={(event) => set(id, { plan: event.target.value })}
                />
              )}
            </Field>
            <Field label="Rate">
              {(props) => (
                <Select
                  {...props}
                  value={rate}
                  onChange={(event) => set(id, { rate: event.target.value })}
                >
                  {rates.map(({ name, label }) => (
                    <option key={name} value={name}>
                      {label}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Amount" error={errors[`${id}.amount`]}>
              {(props) => (
                <Input
                  {...props}
                  value={amount}
                  inputMode="numeric"
                  onChange={(event) => set(id, { amount: event.target.value })}
                />
              )}
            </Field>
            <Button
              className="sm:mt-7"
              onClick={() => {
                onChange(list.filter((item) => item.id !== id));
                add.current?.focus();
              }}
            >
              Remove
              <span className="sr-only">{`: ${plan || 'new exception'}`}</span>
            </Button>
          </li>
        ))}
      </ul>
      <Button
        ref={add}
        className={list.length ? 'mt-4' : undefined}
        onClick={() =>
          onChange([
            ...list,
            {
              id: Math.max(-1, ...list.map((item) => item.id)) + 1,
              plan: '',
              rate: 'email_record',
              amount: '',
            },
          ])
        }
      >
        Add an exception
      </Button>
    </Card>
  );
};

type Review = { card: RateCard; startsAt: string | null; lines: string[] };

const Editor = ({
  first,
  onVersions,
}: {
  first: RateVersion[];
  onVersions: (versions: RateVersion[]) => unknown;
}) => {
  // The versions that the person saw. A different list at the save is a conflict.
  const [base, setBase] = useState(first);
  const active = activeOf(base);
  // A planned version can start while the page is open. That is a conflict too.
  const [seenId, setSeenId] = useState(active!.id);
  const [form, setForm] = useState(() => formOf(active!.card));
  const [later, setLater] = useState(false);
  const [time, setTime] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState('');
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Review | null>(null);
  const area = useRef<HTMLDivElement>(null);

  // The first bad amount gets the focus.
  useEffect(() => {
    if (Object.keys(errors).length)
      area.current?.querySelector<HTMLElement>('[aria-invalid=true]')?.focus();
  }, [errors]);

  // A delete in the history below is no conflict. A new version of a colleague is one, also if the
  // list loads again in the background, so it must not come in here.
  useEffect(
    () =>
      setBase((old) =>
        first.every(({ id }) => old.some((version) => version.id === id))
          ? first
          : old
      ),
    [first]
  );

  const isConflict = (versions: RateVersion[]) =>
    !sameVersions(versions, base) || activeOf(versions)?.id !== seenId;

  useUnsaved(
    JSON.stringify(cardOf(form).card) !==
      JSON.stringify(cardOf(formOf(active!.card)).card)
  );

  const start = (versions: RateVersion[]) => {
    const { id, card } = activeOf(versions)!;
    setBase(versions);
    setSeenId(id);
    setForm(formOf(card));
    setLater(false);
    setTime('');
    setErrors({});
    setProblem('');
    setConflict(false);
    onVersions(versions);
  };

  const reload = async () => {
    try {
      start(await loadVersions());
      area.current?.querySelector('input')?.focus();
    } catch (error) {
      setConflict(false);
      setProblem(textOf(error));
    }
  };

  const openReview = async () => {
    setProblem('');
    setConflict(false);
    const { card, errors } = cardOf(form);
    if (later && !/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(time))
      errors.start = 'Give a day and a time.';
    setErrors(errors);
    if (!card || errors.start) return;
    const startsAt = later ? `${time}:00Z` : null;
    const { before, changes, next } = planOf(base, card, startsAt);
    if (before && !changes.length) {
      setProblem('No rate is different at the start time.');
      return;
    }
    setBusy(true);
    try {
      const [versions, costs] = await Promise.all([
        loadVersions(),
        costsOf(card, 'free'),
      ]);
      if (isConflict(versions)) {
        setConflict(true);
        return;
      }
      const cost = costs[examples.findIndex(({ name }) => name === MOBILE)];
      setReview({
        card,
        startsAt,
        lines: [
          startsAt ? `Starts on ${showTime(startsAt)}.` : 'Starts now.',
          ...(before && before.id !== seenId
            ? [`Compared with the rates from ${showTime(before.starts_at)}:`]
            : []),
          ...changes,
          ...(next
            ? [
                `Other rates start on ${showTime(next.starts_at)}. They replace all of these rates.`,
              ]
            : []),
          `${MOBILE}: ${showNumber(cost.active_credits)} credits now, ` +
            `${showNumber(cost.new_credits)} credits with the new rates.`,
        ],
      });
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };

  const save = async (reason: string) => {
    const { card, startsAt } = review!;
    // The dialog can be open for a long time. A colleague can still save between this check and the
    // next request. The core service does not check that, but the history shows both versions.
    if (isConflict(await loadVersions())) {
      setConflict(true);
      return;
    }
    await core('/rates', 'POST', { card, reason, starts_at: startsAt });
    toast.success('The rates are saved.');
    try {
      start(await loadVersions());
    } catch {
      // The save is good, so the dialog must not ask for one more try.
      setProblem('The rates are saved, but the list is old. Reload the page.');
    }
  };

  return (
    <div ref={area} className="space-y-[18px]">
      {conflict && <Conflict thing="the rates" onReload={reload} />}
      {problem && <Alert status="error">{problem}</Alert>}
      <Card title="Rates" description="Whole numbers only.">
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {rates.map(({ name, label, unit }) => (
            <Field key={name} label={label} hint={unit} error={errors[name]}>
              {(props) => (
                <Input
                  {...props}
                  value={form.amounts[name]}
                  inputMode="numeric"
                  onChange={(event) => {
                    const { value } = event.target;
                    setForm((old) => ({
                      ...old,
                      amounts: { ...old.amounts, [name]: value },
                    }));
                  }}
                />
              )}
            </Field>
          ))}
        </div>
      </Card>
      <Exceptions
        list={form.exceptions}
        errors={errors}
        onChange={(exceptions) => setForm((old) => ({ ...old, exceptions }))}
      />
      <ExampleCosts form={form} active={active!.card} />
      <Card title="Save">
        <div className="grid items-start gap-4 sm:max-w-xl sm:grid-cols-2">
          <Field label="Start">
            {(props) => (
              <Select
                {...props}
                value={later ? 'later' : 'now'}
                onChange={(event) => setLater(event.target.value === 'later')}
              >
                <option value="now">Now</option>
                <option value="later">At a later time</option>
              </Select>
            )}
          </Field>
          {later && (
            <Field label="Start time (UTC)" error={errors.start}>
              {(props) => (
                <Input
                  {...props}
                  type="datetime-local"
                  value={time}
                  onChange={(event) => setTime(event.target.value)}
                />
              )}
            </Field>
          )}
        </div>
        <Button
          variant="primary"
          className="mt-4"
          busy={busy}
          onClick={() => void openReview()}
        >
          Review the change
        </Button>
      </Card>
      <StaffConfirm
        open={review !== null}
        onOpenChange={() => setReview(null)}
        title="Change the rates"
        description={review?.lines.map((line) => (
          <span key={line} className="block">
            {line}
          </span>
        ))}
        confirmLabel="Save the rates"
        reasonRequired
        onConfirm={save}
      />
    </div>
  );
};

const History = ({
  versions,
  onChanged,
}: {
  versions: RateVersion[];
  onChanged: () => Promise<unknown>;
}) => {
  const { nameOf } = useNames();
  const [deleting, setDeleting] = useState<RateVersion | null>(null);
  const states = stateOfVersions(versions);
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">History</h2>
      <DataTable
        label="History"
        rows={versions.map((version, index) => ({
          ...version,
          changes: changesOfCards(
            versions[index + 1]?.card ?? null,
            version.card
          ),
        }))}
        rowKey={({ id }) => id}
        columns={[
          {
            key: 'state',
            header: 'State',
            wrap: true,
            cell: ({ id, starts_at }) =>
              states[id] === 'later' ? (
                `Starts on ${showTime(starts_at)}`
              ) : (
                <span className="block space-y-1">
                  <Badge tone={states[id] === 'active' ? 'success' : 'neutral'}>
                    {states[id] === 'active' ? 'Active' : 'Ended'}
                  </Badge>
                  <span className="block text-[13px] text-mut">
                    {`From ${showTime(starts_at)}`}
                  </span>
                </span>
              ),
          },
          {
            key: 'changes',
            header: 'Changes',
            wrap: true,
            cell: ({ changes }) =>
              changes.length
                ? changes.map((change) => (
                    <span key={change} className="block">
                      {change}
                    </span>
                  ))
                : '–',
          },
          {
            key: 'created_by',
            header: 'Person',
            wrap: true,
            cell: ({ created_by }) => nameOf(created_by),
          },
          { key: 'reason', header: 'Reason', wrap: true },
          {
            key: 'actions',
            header: 'Actions',
            cell: (version) =>
              states[version.id] === 'later' && (
                <Button onClick={() => setDeleting(version)}>
                  Delete
                  <span className="sr-only">
                    {`: starts on ${showTime(version.starts_at)}`}
                  </span>
                </Button>
              ),
          },
        ]}
      />
      <StaffConfirm
        open={deleting !== null}
        onOpenChange={() => setDeleting(null)}
        title="Delete these rates"
        description={
          deleting &&
          `They do not start on ${showTime(deleting.starts_at)}. The rates before them stay active.`
        }
        confirmLabel="Delete"
        danger
        onConfirm={async () => {
          try {
            await core(`/rates/${deleting!.id}`, 'DELETE');
          } finally {
            await onChanged();
          }
          toast.success('The rates are deleted.');
        }}
      />
    </section>
  );
};

export const Rates = () => {
  const { data, error, mutate } = useCore<RateVersion[]>('/rates');
  return (
    <AdminPage
      title="Rates"
      description="What a customer pays in credits, and the limits of each account."
    >
      {data ? (
        <>
          <Editor
            first={data}
            onVersions={(versions) => mutate(versions, { revalidate: false })}
          />
          <History versions={data} onChanged={() => mutate()} />
        </>
      ) : error ? (
        <LoadError error={error} onRetry={mutate} />
      ) : (
        <PageState kind="loading" />
      )}
    </AdminPage>
  );
};
