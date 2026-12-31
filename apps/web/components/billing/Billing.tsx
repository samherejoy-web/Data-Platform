import type { Role, Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import {
  type FormEvent,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from 'react';
import useSWR from 'swr';
import useSWRInfinite from 'swr/infinite';
import { reloadCredits, useCredits } from '@/components/credits/Balance';
import { Alert, PageTitle } from '@/components/shared';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { textOf } from '@/lib/admin/request';
import {
  type Catalog,
  type LedgerRow,
  type Payments,
  cancelPlan,
  keepOrder,
  newKey,
  readLedger,
  readPayments,
  readPlans,
  saveCountry,
  showMoney,
  startCheckout,
} from '@/lib/money/api';
import { PAYS_FROM, countriesIn } from '@/lib/money/countries';
import useOwnRole from 'hooks/useOwnRole';
import { Bounces } from './Bounces';
import { Limits } from './Limits';

type BillingTeam = Pick<Team, 'id' | 'name' | 'slug'>;

// The event of the provider comes some seconds after the checkout.
const WAIT_MS = 3000;
const WAIT_TIMES = 20;

const useDates = () => {
  const { i18n } = useTranslation('common');
  return {
    show: (value: number) => value.toLocaleString(i18n.language),
    day: (value: string) =>
      new Date(value).toLocaleDateString(i18n.language, {
        dateStyle: 'medium',
      }),
    money: (amount: number, currency: string) =>
      showMoney(amount, currency, i18n.language),
  };
};

const Fact = ({ name, value }: { name: string; value: string }) => (
  <div>
    <dt className="text-sm text-mut">{name}</dt>
    <dd className="text-lg font-semibold tabular-nums">{value}</dd>
  </div>
);

const CreditCard = ({ teamId }: { teamId: string }) => {
  const { t } = useTranslation('common');
  const { show, day } = useDates();
  const { data, error } = useCredits(teamId);
  return (
    <Card title={t('credits')}>
      {data ? (
        <dl className="flex flex-wrap gap-x-10 gap-y-4">
          <Fact name={t('credits-ready')} value={show(data.available)} />
          {data.held > 0 && (
            <Fact name={t('credits-held')} value={show(data.held)} />
          )}
          <Fact
            name={t('credits-used')}
            value={
              data.limit === null
                ? show(data.used)
                : t('export-progress', {
                    done: show(data.used),
                    total: show(data.limit),
                  })
            }
          />
          {data.next_expiry && (
            <Fact name={t('credits-expiry')} value={day(data.next_expiry)} />
          )}
        </dl>
      ) : (
        <p className="text-mut">{error ? textOf(error) : t('price-loading')}</p>
      )}
    </Card>
  );
};

/** Without a country, the team gets no contacts, because we cannot sell to each country. */
const CountryCard = ({
  teamId,
  payments,
  onChanged,
}: {
  teamId: string;
  payments: Payments;
  onChanged: (payments: Payments) => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const [country, setCountry] = useState(payments.country ?? '');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const fixed = payments.currency !== null;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setProblem('');
    try {
      onChanged(await saveCountry(teamId, country));
      toast.success(t('billing-country-saved'));
    } catch (error) {
      setProblem(textOf(error));
    }
    setBusy(false);
  };

  return (
    <Card title={t('billing-country')} description={t('billing-country-hint')}>
      <form onSubmit={save} className="flex flex-wrap items-end gap-3">
        <div className="w-full sm:max-w-xs">
          <Field label={t('billing-country')} error={problem || undefined}>
            {(props) => (
              <Select
                {...props}
                required
                value={country}
                disabled={fixed}
                onChange={({ target }) => setCountry(target.value)}
              >
                <option value="">{t('billing-country-select')}</option>
                {countriesIn(i18n.language).map(({ code, name }) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        {!fixed && (
          <Button
            type="submit"
            busy={busy}
            disabled={!country || country === payments.country}
          >
            {t('billing-country-save')}
          </Button>
        )}
      </form>
    </Card>
  );
};

const Shop = ({
  team,
  catalog,
  payments,
}: {
  team: BillingTeam;
  catalog: Catalog;
  payments: Payments;
}) => {
  const { t } = useTranslation('common');
  const { show, money } = useDates();
  const [period, setPeriod] = useState<'month' | 'year'>('month');
  const country = payments.country ?? '';
  const canBuy = PAYS_FROM.includes(country);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState('');
  // The same purchase has the same key until its choice changes.
  const keys = useRef<Record<string, string>>({});
  const currency = (
    payments.currency ?? (country === 'IN' ? 'INR' : 'USD')
  ).toLowerCase() as 'inr' | 'usd';

  const buy = async (item: { plan: string } | { pack: string }) => {
    const name = JSON.stringify([item, period, country]);
    keys.current[name] ??= newKey();
    setBusy(JSON.stringify(item));
    setProblem('');
    try {
      const back = `/teams/${team.slug}/billing`;
      const answer = await startCheckout(team.id, {
        ...item,
        ...('plan' in item && { period }),
        country,
        return_path: back,
        key: keys.current[name],
      });
      if (answer.url) {
        window.location.assign(answer.url);
        return;
      }
      keepOrder({
        key_id: answer.key_id ?? '',
        order_ref: answer.order_ref,
        subscription_ref: answer.subscription_ref,
      });
      window.location.assign(`/teams/${team.slug}/pay`);
    } catch (error) {
      // An ended checkout needs a new key.
      delete keys.current[name];
      setBusy(null);
      setProblem(textOf(error));
    }
  };

  const active = new Set(
    payments.plans.filter(({ renews }) => renews).map(({ plan }) => plan)
  );
  const plans = catalog.plans.filter(
    (plan) => plan.for_sale && plan.month.usd > 0
  );
  const item = (
    key: string,
    name: string,
    credits: string,
    price: string,
    choice: { plan: string } | { pack: string }
  ) => (
    <li
      key={key}
      className="flex flex-wrap items-center gap-3 border-t border-ln py-3 first:border-t-0"
    >
      <span className="mr-auto min-w-0">
        <span className="block font-semibold">{name}</span>
        <span className="block text-mut">{credits}</span>
      </span>
      <span className="tabular-nums">{price}</span>
      {'plan' in choice && active.has(choice.plan) ? (
        <Badge tone="success">{t('plan-active')}</Badge>
      ) : (
        <Button
          variant="primary"
          busy={busy === JSON.stringify(choice)}
          disabled={
            !canBuy || (busy !== null && busy !== JSON.stringify(choice))
          }
          onClick={() => void buy(choice)}
        >
          {t('buy')}
          <span className="sr-only">{`: ${name}`}</span>
        </Button>
      )}
    </li>
  );

  return (
    <>
      {problem && <Alert status="error">{problem}</Alert>}
      <Card title={t('plans')}>
        {!canBuy && (
          <p className="mb-3 text-mut">
            {country ? t('billing-country-no-pay') : t('billing-country-first')}
          </p>
        )}
        <div className="mb-3 sm:max-w-xs">
          <Field label={t('billing-period')}>
            {(props) => (
              <Select
                {...props}
                value={period}
                onChange={({ target }) =>
                  setPeriod(target.value as 'month' | 'year')
                }
              >
                <option value="month">{t('per-month')}</option>
                <option value="year">{t('per-year')}</option>
              </Select>
            )}
          </Field>
        </div>
        <ul>
          {plans.map((plan) =>
            item(
              plan.key,
              plan.name,
              t('plan-credits', { number: show(plan.monthly_credits) }),
              money(plan[period][currency], currency),
              { plan: plan.key }
            )
          )}
        </ul>
        {plans.length === 0 && <p className="text-mut">{t('plans-empty')}</p>}
      </Card>
      {catalog.packs.length > 0 && (
        <Card title={t('packs')} description={t('packs-hint')}>
          <ul>
            {catalog.packs.map((pack) =>
              item(
                pack.key,
                pack.name,
                t('price-credits', {
                  count: pack.credits,
                  number: show(pack.credits),
                }),
                money(pack.price[currency], currency),
                { pack: pack.key }
              )
            )}
          </ul>
        </Card>
      )}
    </>
  );
};

const PlanCard = ({
  teamId,
  catalog,
  payments,
  canPay,
  onChanged,
}: {
  teamId: string;
  catalog: Catalog;
  payments: Payments;
  canPay: boolean;
  onChanged: (payments: Payments) => void;
}) => {
  const { t } = useTranslation('common');
  const { day } = useDates();
  const [asking, setAsking] = useState(false);
  const nameOf = (key: string) =>
    catalog.plans.find((plan) => plan.key === key)?.name ?? key;
  const states = {
    active: t('plan-renews'),
    ending: t('plan-ends'),
    past_due: t('plan-past-due'),
  };
  return (
    <Card
      title={t('current-plan')}
      footer={
        canPay && payments.plans.some(({ renews }) => renews) ? (
          <Button onClick={() => setAsking(true)}>{t('plan-cancel')}</Button>
        ) : undefined
      }
    >
      <p className="text-lg font-semibold">{nameOf(payments.current_plan)}</p>
      {payments.plans.map((plan) => (
        <p key={plan.plan + plan.paid_until} className="text-mut">
          {`${nameOf(plan.plan)}: ${states[plan.status]} ${day(plan.paid_until)}`}
        </p>
      ))}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('plan-cancel-title')}
        description={t('plan-cancel-text')}
        confirmLabel={t('plan-cancel')}
        cancelLabel={t('plan-keep')}
        errorText={t('plan-cancel-failed')}
        danger
        onConfirm={async () => onChanged(await cancelPlan(teamId))}
      />
    </Card>
  );
};

const PaymentList = ({
  payments,
  catalog,
}: {
  payments: Payments;
  catalog: Catalog;
}) => {
  const { t } = useTranslation('common');
  const { day, money } = useDates();
  const states = {
    paid: t('payment-paid'),
    partly_returned: t('payment-partly-returned'),
    returned: t('payment-returned'),
  };
  const nameOf = (key: string) =>
    [...catalog.plans, ...catalog.packs].find((one) => one.key === key)?.name ??
    key;
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">{t('payments')}</h2>
      <DataTable
        label={t('payments')}
        rows={payments.payments}
        rowKey={({ id }) => id}
        empty={t('payments-empty')}
        columns={[
          {
            key: 'paid_at',
            header: t('export-date'),
            cell: ({ paid_at }) => day(paid_at),
          },
          {
            key: 'item',
            header: t('payment-item'),
            cell: ({ item }) => nameOf(item),
          },
          {
            key: 'amount',
            header: t('payment-amount'),
            align: 'end',
            cell: ({ amount, currency }) => money(amount, currency),
          },
          {
            key: 'status',
            header: t('export-status'),
            cell: ({ status }) => states[status],
          },
        ]}
      />
    </section>
  );
};

const Ledger = ({ teamId }: { teamId: string }) => {
  const { t } = useTranslation('common');
  const { day, show } = useDates();
  type Page = Awaited<ReturnType<typeof readLedger>>;
  const { data, error, isLoading, size, setSize } = useSWRInfinite(
    (index: number, last: Page | null) =>
      last && !last.next_before
        ? null
        : ['credit-ledger', teamId, index ? last?.next_before : undefined],
    ([, team, before]) => readLedger(team, before ?? undefined)
  );
  const kinds: Record<LedgerRow['kind'], string> = {
    grant: t('ledger-grant'),
    charge: t('ledger-charge'),
    give_back: t('ledger-give-back'),
    expire: t('ledger-expire'),
    adjust: t('ledger-adjust'),
  };
  const sources: Record<string, string> = {
    free: t('ledger-free'),
    plan: t('ledger-plan'),
    pack: t('ledger-pack'),
    staff: t('ledger-staff'),
  };
  return (
    <section className="space-y-3">
      <h2 className="text-[17px] font-semibold">{t('ledger')}</h2>
      <DataTable
        label={t('ledger')}
        rows={data?.flatMap(({ rows }) => rows) ?? []}
        rowKey={({ id }) => id}
        loading={isLoading}
        empty={t('ledger-empty')}
        error={
          error && !data ? (
            <PageState kind="error" description={textOf(error)} />
          ) : undefined
        }
        columns={[
          {
            key: 'created_at',
            header: t('export-date'),
            cell: ({ created_at }) => day(created_at),
          },
          {
            key: 'kind',
            header: t('ledger-kind'),
            cell: ({ kind, source }) =>
              source ? `${kinds[kind]}: ${sources[source]}` : kinds[kind],
          },
          {
            key: 'credits',
            header: t('credits'),
            align: 'end',
            cell: ({ credits }) => `${credits > 0 ? '+' : ''}${show(credits)}`,
          },
          {
            key: 'balance_after',
            header: t('ledger-balance'),
            align: 'end',
            cell: ({ balance_after }) => show(balance_after),
          },
          {
            key: 'ends_at',
            header: t('credits-expiry'),
            cell: ({ ends_at }) => (ends_at ? day(ends_at) : '–'),
          },
        ]}
      />
      {data?.[data.length - 1].next_before && (
        <Button onClick={() => void setSize(size + 1)}>{t('show-more')}</Button>
      )}
    </section>
  );
};

/** The message after the checkout. It asks again until the payment is here. */
const Result = ({
  payments,
  onReload,
}: {
  payments: Payments;
  onReload: () => unknown;
}) => {
  const { t } = useTranslation('common');
  const router = useRouter();
  const { checkout, slug } = router.query;
  const [first] = useState(payments.payments.length);
  const [tries, setTries] = useState(0);
  const arrived = payments.payments.length > first;
  const waits = checkout === 'done' && !arrived && tries < WAIT_TIMES;

  useEffect(() => {
    if (!waits) return;
    const timer = setTimeout(() => {
      setTries((old) => old + 1);
      void onReload();
    }, WAIT_MS);
    return () => clearTimeout(timer);
  }, [waits, tries, onReload]);

  if (checkout !== 'done' && checkout !== 'cancelled') return null;
  return (
    <Alert status="success">
      <p>
        {checkout === 'cancelled'
          ? t('checkout-cancelled')
          : arrived
            ? t('checkout-paid')
            : t('checkout-wait')}
      </p>
      <Button
        className="mt-2"
        onClick={() =>
          void router.replace(
            { pathname: router.pathname, query: { slug } },
            undefined,
            { shallow: true }
          )
        }
      >
        {t('close-message')}
      </Button>
    </Alert>
  );
};

/** The credits, the plan, the payments and the limits of a team. */
export const Billing = ({ team }: { team: Team }) => {
  const role = useOwnRole(team.slug);
  return (
    <BillingOf team={team} role={role}>
      {role === 'OWNER' && <Limits team={team} />}
    </BillingOf>
  );
};

/** `readOnly` is for staff who look at the page of a customer. */
export const BillingOf = ({
  team,
  role,
  readOnly = false,
  children,
}: {
  team: BillingTeam;
  role?: Role;
  readOnly?: boolean;
  children?: ReactNode;
}) => {
  const { t } = useTranslation('common');
  const reads = role === 'OWNER' || role === 'ADMIN' || role === 'BILLING';
  const pays = !readOnly && (role === 'OWNER' || role === 'BILLING');
  const { data: catalog, error: planError } = useSWR(
    reads ? ['plans', team.id] : null,
    () => readPlans(team.id)
  );
  const {
    data: payments,
    error,
    mutate,
  } = useSWR(reads ? ['payments', team.id] : null, () => readPayments(team.id));
  const problem = planError ?? error;
  const count = payments?.payments.length;

  // A new payment adds credits.
  useEffect(() => {
    if (count !== undefined) void reloadCredits(team.id);
  }, [count, team.id]);

  return (
    <div className="space-y-[18px]">
      <PageTitle title={`${t('credits-and-billing')}, ${team.name}`} />
      <h1 className="text-xl font-semibold">{t('credits-and-billing')}</h1>
      {payments && <Result payments={payments} onReload={mutate} />}
      <CreditCard teamId={team.id} />
      {role === 'MEMBER' && (
        <p className="text-mut">{t('billing-ask-owner')}</p>
      )}
      {problem && !(catalog && payments) && (
        <PageState
          kind="error"
          description={textOf(problem)}
          action={
            <Button onClick={() => void mutate()}>{t('search-retry')}</Button>
          }
        />
      )}
      {catalog && payments && (
        <>
          {pays && (
            <CountryCard
              teamId={team.id}
              payments={payments}
              onChanged={(next) => void mutate(next, { revalidate: false })}
            />
          )}
          <PlanCard
            teamId={team.id}
            catalog={catalog}
            payments={payments}
            canPay={pays}
            onChanged={(next) => {
              void mutate(next, { revalidate: false });
              toast.success(t('plan-cancelled'));
            }}
          />
          {pays && <Shop team={team} catalog={catalog} payments={payments} />}
        </>
      )}
      {!readOnly &&
        (role === 'OWNER' || role === 'ADMIN' || role === 'MEMBER') && (
          <Bounces teamId={team.id} />
        )}
      {children}
      {catalog && payments && (
        <PaymentList payments={payments} catalog={catalog} />
      )}
      {reads && <Ledger teamId={team.id} />}
    </div>
  );
};
