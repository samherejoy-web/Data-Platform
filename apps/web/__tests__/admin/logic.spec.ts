import { areasOf, rolesOf } from '@/lib/admin/areas';
import { type ChainPart, checkChain } from '@/lib/admin/chain';
import { changesOf, dayRange, showTime } from '@/lib/admin/format';
import { move } from '@/lib/admin/order';
import {
  catalogOf,
  changesOfCatalogs,
  formOfCatalog,
  newItem,
} from '@/lib/admin/plans';
import {
  cardOf,
  changesOfCards,
  formOf,
  planOf,
  stateOfVersions,
} from '@/lib/admin/rates';
import { RequestError } from '@/lib/admin/request';
import { showMoney } from '@/lib/money/api';

describe('the navigation', () => {
  it.each([
    [
      'superadmin',
      [
        'Overview',
        'Fields',
        'Imports',
        'Companies',
        'Customers',
        'Suppression',
        'Markets',
        'Jobs',
        'Plans',
        'Rates',
        'Brand',
        'Audit',
      ],
    ],
    ['operations', ['Overview', 'Fields', 'Imports', 'Companies', 'Jobs']],
    ['finance', ['Overview', 'Customers', 'Plans', 'Rates']],
    ['compliance', ['Overview', 'Suppression', 'Markets', 'Audit']],
    ['support', ['Overview', 'Customers', 'Suppression', 'Markets']],
  ] as const)('of %s has only its own pages', (role, labels) => {
    expect(areasOf(role).map(({ label }) => label)).toEqual([
      ...labels,
      'Security',
    ]);
  });

  it('gives the roles of a page to its guard', () => {
    expect(rolesOf('/admin/brand')).toEqual(['superadmin']);
    expect(() => rolesOf('/admin/nothing')).toThrow();
  });
});

describe('the check of the audit chain', () => {
  const part = (values: Partial<ChainPart>): ChainPart => ({
    ok: true,
    first_bad_id: null,
    checked: 10,
    next_after: null,
    ...values,
  });
  const refuse = (code: string) => new RequestError(409, code, 'No');

  const run = async (
    answers: (ChainPart | Error)[],
    stopAfter = Infinity,
    failWait = false
  ) => {
    const asked: number[] = [];
    const progress: [number, boolean][] = [];
    const result = await checkChain({
      read: async (after) => {
        asked.push(after);
        const answer = answers[asked.length - 1];
        if (answer instanceof Error) throw answer;
        return answer;
      },
      wait: async () => {
        if (failWait) throw new Error('No wait is necessary');
      },
      stopped: () => asked.length >= stopAfter,
      onProgress: (checked, waiting) => progress.push([checked, waiting]),
    });
    return { result, asked, progress };
  };

  it('adds the rows of all parts, and starts at 0', async () => {
    const { result, asked, progress } = await run(
      [
        part({ next_after: 10 }),
        part({ next_after: 20 }),
        part({ checked: 3 }),
      ],
      Infinity,
      true
    );
    expect(asked).toEqual([0, 10, 20]);
    expect(result).toEqual({ state: 'complete', checked: 23 });
    expect(progress).toContainEqual([20, false]);
  });

  it('sends the same part again when a different check runs', async () => {
    const { result, asked, progress } = await run([
      part({ next_after: 10 }),
      refuse('check_running'),
      refuse('check_running'),
      part({}),
    ]);
    expect(asked).toEqual([0, 10, 10, 10]);
    expect(progress).toContainEqual([10, true]);
    expect(result).toEqual({ state: 'complete', checked: 20 });
  });

  it('says where the chain is broken', async () => {
    const { result } = await run([
      part({ next_after: 10 }),
      part({ ok: false, first_bad_id: 14, checked: 4 }),
    ]);
    expect(result).toEqual({ state: 'broken', checked: 14, badId: 14 });
  });

  it('a log that became shorter is a failed check', async () => {
    const { result } = await run([
      part({ next_after: 10 }),
      refuse('log_changed'),
    ]);
    expect(result).toEqual({ state: 'shorter', checked: 10 });
  });

  it('never says "complete" after a stop', async () => {
    const { result, asked } = await run([part({ next_after: 10 })], 1);
    expect(asked).toEqual([0]);
    expect(result).toEqual({ state: 'stopped', checked: 10 });
  });

  it('gives other errors to the page', async () => {
    await expect(
      run([new RequestError(502, 'core_unavailable', 'Down')])
    ).rejects.toMatchObject({ status: 502 });
  });
});

describe('the texts', () => {
  it('shows a time in UTC', () => {
    expect(showTime('2026-12-25T13:05:59.123456+00:00')).toBe(
      '25 Dec 2026, 13:05 UTC'
    );
    expect(showTime('2026-12-26T00:30:00+05:30')).toBe(
      '25 Dec 2026, 19:00 UTC'
    );
  });

  it('includes the last day of a range', () => {
    expect(dayRange('2026-12-24', '2026-12-31')).toEqual({
      from: '2026-12-24T00:00:00Z',
      to: '2027-01-01T00:00:00Z',
    });
    expect(dayRange('', '')).toEqual({});
  });

  it('shows only the values that changed', () => {
    expect(
      changesOf({ label: 'A', on: true, list: ['x'] }, { label: 'B', on: true })
    ).toEqual([
      { name: 'label', before: 'A', after: 'B' },
      { name: 'list', before: 'x', after: '–' },
    ]);
    expect(changesOf(null, { on: false, empty: null })).toEqual([
      { name: 'on', before: '–', after: 'no' },
    ]);
    expect(changesOf(null, null)).toEqual([]);
  });

  it('shows the parts of a value that is an object', () => {
    const card = { email: 1, plans: { pro: { email: 2 } } };
    expect(
      changesOf(
        { card },
        { card: { ...card, email: 3, plans: { pro: { email: 4 } } } }
      )
    ).toEqual([
      { name: 'card.email', before: '1', after: '3' },
      { name: 'card.plans.pro.email', before: '2', after: '4' },
    ]);
  });

  it('shows a change of a list, also if the words are the same', () => {
    expect(changesOf({ list: ['a, b'] }, { list: ['a', 'b'] })).toEqual([
      { name: 'list', before: '"a, b"', after: 'a, b' },
    ]);
  });

  it.each(['12026-01-01', '2026-13-45', 'x', '9999-12-31'])(
    'leaves out the day %s, because its end is no valid time',
    (day) => expect(dayRange('', day)).toEqual({})
  );
});

it('moves one item', () => {
  expect(move(['a', 'b', 'c'], 0, 2)).toEqual(['b', 'c', 'a']);
  expect(move(['a', 'b', 'c'], 2, 0)).toEqual(['c', 'a', 'b']);
  expect(move(['a', 'b', 'c'], 0, 9)).toEqual(['b', 'c', 'a']);
});

describe('the rates', () => {
  const card = {
    email_record: 1,
    mobile_phone: 5,
    other_phone: 2,
    companies_per_credit: 5,
    repeat_free_months: 12,
    bounce_days: 14,
    free_plan_credits: 25,
    approval_over_records: 25,
    daily_export_limit: 10_000,
    rollover_months: 1,
    pack_expiry_months: 12,
    grace_days: 3,
    plans: { pro: { mobile_phone: 4, daily_export_limit: 50_000 } },
  };

  it('keeps each value, also the values of a plan', () => {
    expect(cardOf(formOf(card))).toEqual({ card, errors: {} });
  });

  it.each([
    ['1.5', 'email_record'],
    ['', 'email_record'],
    ['-1', 'email_record'],
    ['1e3', 'email_record'],
    ['100001', 'email_record'],
    ['0', 'companies_per_credit'],
  ])('refuses the amount "%s"', (text, name) => {
    const form = formOf(card);
    form.amounts[name] = text;
    const { card: result, errors } = cardOf(form);
    expect(result).toBeNull();
    expect(Object.keys(errors)).toEqual([name]);
  });

  it('refuses a bad plan name and the same exception two times', () => {
    const form = formOf(card);
    form.exceptions.push(
      { id: 8, plan: 'Pro Plan', rate: 'mobile_phone', amount: '1' },
      { id: 9, plan: 'pro', rate: 'mobile_phone', amount: '1' }
    );
    const { card: result, errors } = cardOf(form);
    expect(result).toBeNull();
    expect(Object.keys(errors).sort()).toEqual(['8.plan', '9.plan']);
  });

  it('names the differences of two cards', () => {
    expect(
      changesOfCards(card, {
        ...card,
        mobile_phone: 6,
        plans: { pro: { mobile_phone: 4 } },
      })
    ).toEqual([
      'Mobile phone: 5 → 6',
      'pro, Daily export limit: 50,000 → no exception',
    ]);
    expect(changesOfCards(null, card)).toEqual([]);
  });

  it('knows which version is active', () => {
    const version = (
      id: number,
      starts_at: string,
      created_at = starts_at
    ) => ({
      id,
      starts_at,
      created_at,
      card,
      created_by: 'x',
      reason: 'A reason',
    });
    const now = Date.parse('2026-12-25T12:00:00Z');
    const versions = [
      version(3, '2026-12-26T00:00:00Z', '2026-12-25T11:00:00Z'),
      // The clock of the browser is behind the clock of the database.
      version(2, '2026-12-25T12:00:05Z'),
      version(1, '2026-12-24T00:00:00Z'),
    ];
    expect(stateOfVersions(versions, now)).toEqual({
      3: 'later',
      2: 'active',
      1: 'past',
    });
  });

  describe('with rates that start later', () => {
    const version = (id: number, starts_at: string, mobile_phone: number) => ({
      id,
      starts_at,
      created_at: '2026-12-01T00:00:00Z',
      card: { ...card, mobile_phone },
      created_by: 'x',
      reason: 'A reason',
    });
    const now = Date.parse('2026-12-25T12:00:00Z');
    const january = version(2, '2027-01-01T00:00:00Z', 6);
    const versions = [january, version(1, '2026-12-01T00:00:00Z', 5)];
    const mine = { ...card, email_record: 2 };

    it('compares with the rates at the start time, and not with the rates of now', () => {
      const plan = planOf(versions, mine, '2027-02-01T00:00:00Z', now);
      expect(plan.before).toBe(january);
      expect(plan.changes).toEqual([
        'Email record: 1 → 2',
        'Mobile phone: 6 → 5',
      ]);
      expect(plan.next).toBeUndefined();
    });

    it('gives the version that replaces a change of now', () => {
      const plan = planOf(versions, mine, null, now);
      expect(plan.changes).toEqual(['Email record: 1 → 2']);
      expect(plan.next).toBe(january);
    });

    it('has nothing to compare with before the first version', () => {
      const plan = planOf(versions, mine, '2020-01-01T00:00:00Z', now);
      expect(plan.before).toBeUndefined();
      expect(plan.next?.id).toBe(1);
    });
  });
});

describe('the plans', () => {
  const plan = (key: string, usd: number) => ({
    key,
    name: key,
    monthly_credits: 100,
    month: { inr: usd * 80, usd },
    year: { inr: usd * 800, usd: usd * 10 },
    for_sale: true,
  });
  const pack = {
    key: 'small',
    name: 'Small',
    credits: 500,
    price: { inr: 99_950, usd: 1999 },
  };
  const catalog = {
    plans: [plan('free', 0), plan('pro', 4950)],
    packs: [pack],
  };

  it('stay the same through the form', () => {
    const { catalog: same, errors } = catalogOf(formOfCatalog(catalog));
    expect(errors).toEqual({});
    expect(same).toEqual(catalog);
    expect(changesOfCatalogs(catalog, same)).toEqual([]);
  });

  it('refuse wrong numbers, keys and prices', () => {
    const form = formOfCatalog(catalog);
    const [free, pro] = form.plans;
    free.monthUsd = '1';
    pro.monthUsd = '49.999';
    pro.yearUsd = '0';
    pro.credits = '1.5';
    const twin = { ...newItem(), key: 'pro', name: ' ' };
    const { errors } = catalogOf({ plans: [free, pro, twin], packs: [] });
    expect(Object.keys(errors)).toEqual(
      expect.arrayContaining([
        `${free.id}.monthUsd`,
        `${pro.id}.monthUsd`,
        `${pro.id}.yearUsd`,
        `${pro.id}.credits`,
        `${twin.id}.key`,
        `${twin.id}.name`,
      ])
    );
  });

  it('show each change before the save', () => {
    const next = {
      plans: [catalog.plans[0], plan('pro', 5950)],
      packs: [],
    };
    const text = changesOfCatalogs(catalog, next).join('\n');
    expect(text).toContain('plan pro, price for a month');
    expect(text).toContain('Removed pack small');
  });
});

it('shows the smallest unit of a currency as an amount', () => {
  expect(showMoney(4900, 'usd')).toBe('$49');
  expect(showMoney(1999, 'usd')).toBe('$19.99');
  expect(showMoney(99_950, 'inr')).toBe('₹999.50');
});
