import {
  type SearchField,
  type ShownColumn,
  fromFilters,
  fromView,
  initials,
  linesOf,
  moveColumn,
  nearPages,
  nextSort,
  pageCount,
  requestColumns,
  safeUrl,
  startState,
  toFilters,
  toView,
} from '@/lib/search/state';

const field = (key: string, more: Partial<SearchField> = {}): SearchField => ({
  key,
  label: key,
  entity: 'person',
  type: 'keyword',
  group: 'Person',
  sortable: true,
  visible: true,
  can_reveal: true,
  can_export: true,
  operators: ['is', 'known'],
  ...more,
});
const city = {
  field: 'city',
  op: 'is' as const,
  values: ['Pune'],
  exclude: false,
  match: 'any' as const,
};
const column = (key: string, pinned = false): ShownColumn => ({
  key,
  pinned,
  width: 'normal',
});

describe('filters', () => {
  it('change into a tree and back', () => {
    expect(toFilters([])).toEqual({});
    expect(fromFilters(toFilters([city]))).toEqual([city]);
    expect(fromFilters({})).toEqual([]);
    expect(fromFilters({ any: [city] })).toEqual([city]);
    // Two alternatives are one part.
    expect(fromFilters({ any: [city, city] })).toEqual([{ any: [city, city] }]);
  });

  it('reads one value on each line', () => {
    expect(linesOf(' Owner, Founder\r\nVP\n\nVP\tHead ')).toEqual([
      'Owner, Founder',
      'VP',
      'Head',
    ]);
  });
});

describe('columns', () => {
  it('asks for the links, but only for fields that the team can use', () => {
    const fields = [
      field('full_name'),
      field('website'),
      field('person_linkedin_url', { visible: false }),
    ];
    const shown = [column('full_name'), column('secret'), column('website')];
    expect(requestColumns(shown, fields)).toEqual(['full_name', 'website']);
  });

  it('moves a column inside its own part', () => {
    const columns = [column('a'), column('b', true), column('c')];
    const keys = (list: ShownColumn[]) => list.map(({ key }) => key).join('');
    expect(keys(moveColumn(columns, 'c', -1))).toBe('bca');
    expect(keys(moveColumn(columns, 'a', -1))).toBe('bac');
    expect(keys(moveColumn(columns, 'c', 1))).toBe('bac');
    expect(keys(moveColumn(columns, 'x', 1))).toBe('bac');
  });
});

it('sorts up, then down, then in the normal order', () => {
  const up = nextSort([], 'city');
  const down = nextSort(up, 'city');
  expect(up).toEqual([{ field: 'city', descending: false }]);
  expect(down).toEqual([{ field: 'city', descending: true }]);
  expect(nextSort(down, 'city')).toEqual([]);
  expect(nextSort(down, 'title')).toEqual([
    { field: 'title', descending: false },
  ]);
});

it('shows the pages of the first 10,000 results', () => {
  expect(pageCount(0, 25)).toBe(1);
  expect(pageCount(26, 25)).toBe(2);
  expect(pageCount(90_000, 100)).toBe(100);
  expect(nearPages(1, 1)).toEqual([1]);
  expect(nearPages(1, 3)).toEqual([1, 2, 3]);
  expect(nearPages(50, 100)).toEqual([1, null, 49, 50, 51, null, 100]);
});

it('makes a link only from a web address', () => {
  expect(safeUrl('acme.example')).toBe('https://acme.example/');
  expect(safeUrl('http://acme.example/a')).toBe('http://acme.example/a');
  expect(safeUrl('https://in.linkedin.com/in/asha', 'linkedin.com')).toBe(
    'https://in.linkedin.com/in/asha'
  );
  for (const bad of [
    'javascript:alert(1)',
    'data:text/html,x',
    'https://user@acme.example',
    'localhost',
    '',
    null,
    7,
  ])
    expect(safeUrl(bad)).toBeNull();
  for (const bad of [
    'https://evil.example/linkedin.com',
    'https://notlinkedin.com/in/x',
  ])
    expect(safeUrl(bad, 'linkedin.com')).toBeNull();
});

it('makes the letters of a company', () => {
  expect(initials('Acme Tools Ltd')).toBe('AT');
  expect(initials('(3M) & co')).toBe('3C');
  expect(initials('  ')).toBe('');
});

describe('a saved view', () => {
  const fields = [
    field('full_name'),
    field('city'),
    field('email', { type: 'email', operators: ['known'], sortable: false }),
  ];
  const state = {
    ...startState('person'),
    filters: [city],
    columns: [{ ...column('full_name', true), width: 'wide' as const }],
    sort: [{ field: 'city', descending: true }],
    size: 50,
  };

  it('gives the same state again', () => {
    expect(fromView(toView(state), fields)).toEqual({ state, missing: [] });
  });

  it('names the fields that are not there now', () => {
    const view = toView({
      ...state,
      filters: [city, { any: [city, { ...city, field: 'gone' }] }],
      columns: [...state.columns, column('old')],
      sort: [{ field: 'email', descending: false }],
    });
    const { state: found, missing } = fromView(view, fields);
    expect(missing).toEqual(['gone', 'old']);
    expect(found.filters).toEqual([city]);
    expect(found.columns).toEqual(state.columns);
    expect(found.sort).toEqual([]);
  });

  it('reads a view that has no form', () => {
    const { state: found } = fromView({ filters: {}, columns: [] }, fields);
    expect(found).toEqual(startState('person'));
    const broken = { layout: [null], sort: [null], size: 7 };
    expect(
      fromView({ filters: broken, columns: ['city'] }, fields).state.columns
    ).toEqual([column('city')]);
  });
});
