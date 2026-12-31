/** The state of the search page, and the changes of it. No code here needs a browser. */

export type Entity = 'person' | 'company';

export type Op =
  | 'is'
  | 'contains'
  | 'phrase'
  | 'starts_with'
  | 'known'
  | 'unknown'
  | 'between'
  | 'before'
  | 'after';

export type Rule = {
  field: string;
  op: Op;
  values: string[];
  exclude: boolean;
  match: 'any' | 'all';
};

export type Filters = { all?: Node[] | null; any?: Node[] | null };
export type Node = Rule | Filters;
export type Sort = { field: string; descending: boolean };

export type SearchField = {
  key: string;
  label: string;
  entity: Entity;
  type:
    | 'text'
    | 'keyword'
    | 'keyword_list'
    | 'integer'
    | 'decimal'
    | 'boolean'
    | 'date'
    | 'url'
    | 'email'
    | 'phone';
  group: string;
  sortable: boolean;
  visible: boolean;
  /** The plan of the team gives the value of this field. */
  can_reveal: boolean;
  can_export: boolean;
  /** Empty if the field is not a filter. */
  operators: Op[];
};

export type Width = 'narrow' | 'normal' | 'wide';
export type ShownColumn = { key: string; pinned: boolean; width: Width };

export type SearchState = {
  entity: Entity;
  /** All of these must match. A group from a saved view stays as one part. */
  filters: Node[];
  columns: ShownColumn[];
  sort: Sort[];
  size: number;
};

export const SIZES = [25, 50, 100];
export const RESULT_LIMIT = 10_000;
export const WIDTHS: Record<Width, number> = {
  narrow: 120,
  normal: 190,
  wide: 320,
};
/** A search for words in the main text fields. It is not a field of the registry. */
export const ANYWHERE = 'anywhere';
export const ANYWHERE_OPS: Op[] = ['contains', 'phrase'];
/** Filters that are not fields. `company` has no units, and `company_tree` has all units below. */
export const COMPANY = 'company';
export const TREE = 'company_tree';
export const CENTRE = 'global_centre';
export const SPECIAL_OPS: Record<string, Op[]> = {
  [ANYWHERE]: ANYWHERE_OPS,
  [COMPANY]: ['is'],
  [TREE]: ['is'],
  [CENTRE]: ['is'],
};
/** The service has the same limit. The filters of the page are the first level. */
export const MAX_LEVELS = 3;
/** These operators have no value. */
export const NO_VALUE: Op[] = ['known', 'unknown'];

const START: Record<Entity, string[]> = {
  person: [
    ...['full_name', 'title', 'company_name', 'city', 'country'],
    ...['employee_count', 'primary_email', 'mobile_phone'],
  ],
  company: [
    ...['company_name', 'industry', 'company_city', 'company_country'],
    ...['employee_count', 'founded_year', 'website'],
  ],
};
const WIDE = ['title', 'industry', 'company_name'];
/** The cells with a name also show these links. */
const LINKS = ['person_linkedin_url', 'website', 'company_linkedin_url'];

export const startState = (entity: Entity): SearchState => ({
  entity,
  filters: [],
  columns: START[entity].map((key, index) => ({
    key,
    pinned: index === 0,
    width: WIDE.includes(key)
      ? 'wide'
      : key === 'employee_count'
        ? 'narrow'
        : 'normal',
  })),
  sort: [],
  size: 25,
});

const WHOLE = /^-?\d{1,18}$/;
const DECIMAL = /^-?\d{1,18}(\.\d{1,18})?$/;
const isDay = (value: string) => {
  const day = new Date(`${value}T00:00:00Z`);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    !Number.isNaN(day.getTime()) &&
    day.toISOString().startsWith(value)
  );
};

/** What is wrong with the values, or null. The service has the same rules. */
export const valueFault = (
  type: SearchField['type'] | undefined,
  op: Op,
  values: string[]
): 'number' | 'date' | 'range' | null => {
  const given = values.filter(Boolean);
  const isNumber = type === 'integer' || type === 'decimal';
  const form = type === 'integer' ? WHOLE : DECIMAL;
  if (isNumber && !given.every((value) => form.test(value))) return 'number';
  if (type === 'date' && !given.every(isDay)) return 'date';
  if (op !== 'between' || given.length < 2) return null;
  const [low, high] = isNumber ? given.map(Number) : given;
  return low > high ? 'range' : null;
};

export const isRule = (node: Node): node is Rule => 'field' in node;

/** The number of levels of groups in a node. A rule has none. */
export const levelsOf = (node: Node): number =>
  isRule(node)
    ? 0
    : 1 +
      Math.max(0, ...[...(node.all ?? []), ...(node.any ?? [])].map(levelsOf));

/** The filters for the core service. */
export const toFilters = (nodes: Node[]): Filters =>
  nodes.length ? { all: nodes } : {};

/** The parts of a tree that the page can show one by one. */
export const fromFilters = (tree: Filters): Node[] => {
  if (tree.any?.length) return tree.any.length === 1 ? tree.any : [tree];
  return tree.all ?? [];
};

/** The columns that the request needs: the shown ones, and the links in their cells. */
export const requestColumns = (
  columns: ShownColumn[],
  fields: SearchField[]
) => {
  const usable = new Set(
    fields.filter(({ visible }) => visible).map(({ key }) => key)
  );
  const keys = [...columns.map(({ key }) => key), ...LINKS];
  return Array.from(new Set(keys)).filter((key) => usable.has(key));
};

/** Pinned columns come first, and the other order stays. */
export const inOrder = (columns: ShownColumn[]) => [
  ...columns.filter(({ pinned }) => pinned),
  ...columns.filter(({ pinned }) => !pinned),
];

export const moveColumn = (
  columns: ShownColumn[],
  key: string,
  step: -1 | 1
) => {
  const result = inOrder(columns);
  const from = result.findIndex((column) => column.key === key);
  const to = from + step;
  // A column stays in its own part, pinned or not pinned.
  if (from < 0 || result[to]?.pinned !== result[from].pinned) return result;
  [result[from], result[to]] = [result[to], result[from]];
  return result;
};

/** The next sort after a click on a header: up, down, and then the normal order. */
export const nextSort = (sort: Sort[], field: string): Sort[] => {
  const [present] = sort;
  if (present?.field !== field) return [{ field, descending: false }];
  return present.descending ? [] : [{ field, descending: true }];
};

export const pageCount = (total: number, size: number) =>
  Math.max(1, Math.ceil(Math.min(total, RESULT_LIMIT) / size));

/** The page numbers near the present page. A null is a gap. */
export const nearPages = (page: number, count: number) => {
  const wanted = [1, page - 1, page, page + 1, count].filter(
    (item) => item >= 1 && item <= count
  );
  const result: (number | null)[] = [];
  for (const item of Array.from(new Set(wanted)).sort((a, b) => a - b)) {
    const last = result.at(-1);
    if (typeof last === 'number' && item > last + 1) result.push(null);
    result.push(item);
  }
  return result;
};

/** The values of a text with one value on each line. A value can have a comma in it. */
export const linesOf = (text: string) =>
  Array.from(
    new Set(
      text
        .split(/[\n\r\t]+/)
        .map((line) => line.trim())
        .filter(Boolean)
    )
  );

/** A web address that is safe in a link, or null. */
export const safeUrl = (value: unknown, host?: string) => {
  if (typeof value !== 'string' || !value.trim()) return null;
  const text = value.trim();
  try {
    const url = new URL(
      /^[a-z][a-z0-9+.-]*:/i.test(text) ? text : `https://${text}`
    );
    const good =
      ['http:', 'https:'].includes(url.protocol) &&
      !url.username &&
      url.hostname.includes('.') &&
      (!host || url.hostname === host || url.hostname.endsWith(`.${host}`));
    return good ? url.href : null;
  } catch {
    return null;
  }
};

const LETTER = new RegExp('[\\p{L}\\p{N}]', 'u');

/** The first letters of a company name, for a company without a logo. */
export const initials = (name: string) =>
  name
    .split(/\s+/)
    .map((word) => LETTER.exec(word)?.[0] ?? '')
    .join('')
    .slice(0, 2)
    .toUpperCase();

// Saved views

export const toView = ({
  entity,
  filters,
  columns,
  sort,
  size,
}: SearchState) => ({
  filters: {
    form: 1,
    entity,
    tree: toFilters(filters),
    sort,
    size,
    layout: columns.map(({ key, pinned, width }) => ({ key, pinned, width })),
  },
  columns: columns.map(({ key }) => key),
});

const list = (value: unknown): any[] => (Array.isArray(value) ? value : []);

/** The mark for a part of a view that has no name. */
const NO_NAME = '?';

/**
 * A part of a stored tree in its full form, or null. The service does not examine the tree, so it
 * can have each form. `onLost` gets the key of each field that cannot be used.
 */
const readNode = (
  node: any,
  opsOf: (key: string) => Op[],
  onLost: (key: string) => void
): Node | null => {
  if (typeof node?.field === 'string') {
    const { field, op, values = [], exclude, match } = node;
    const good =
      opsOf(field).includes(op) &&
      Array.isArray(values) &&
      values.every((value) => typeof value === 'string') &&
      (NO_VALUE.includes(op) ? !values.length : values.some(Boolean));
    if (!good) {
      onLost(field);
      return null;
    }
    return {
      field,
      op,
      values,
      exclude: exclude === true,
      match: match === 'all' ? 'all' : 'any',
    };
  }
  const name = node?.any?.length ? 'any' : 'all';
  const parts = node?.[name];
  if (!Array.isArray(parts)) {
    onLost(NO_NAME);
    return null;
  }
  const read = parts.map((part) => readNode(part, opsOf, onLost));
  // Without one of its parts, a group has a different meaning.
  return read.every((part) => part !== null) ? { [name]: read } : null;
};

export const entityOfView = (filters: Record<string, unknown>): Entity =>
  filters.entity === 'company' ? 'company' : 'person';

/**
 * The state of a saved view. A field can be archived after the save, or can need a different plan.
 * Such parts are not in the state, and `missing` has their keys.
 */
export const fromView = (
  view: { filters: Record<string, any>; columns: string[] },
  fields: SearchField[]
): { state: SearchState; missing: string[] } => {
  const entity = entityOfView(view.filters);
  const known = new Map(fields.map((field) => [field.key, field]));
  const missing = new Set<string>();
  const opsOf = (key: string) =>
    SPECIAL_OPS[key] ?? known.get(key)?.operators ?? [];
  const { tree } = view.filters;
  const parts = list(tree?.any).length ? fromFilters(tree) : list(tree?.all);
  const filters = parts
    .map((node) => readNode(node, opsOf, (key) => missing.add(key)))
    .filter((node) => node !== null);
  const layout = new Map(
    list(view.filters.layout).map((column) => [column?.key, column])
  );
  const columns = view.columns.flatMap((key): ShownColumn[] => {
    if (!known.get(key)?.visible) {
      missing.add(key);
      return [];
    }
    const { pinned, width } = layout.get(key) ?? {};
    return [
      {
        key,
        pinned: pinned === true,
        width: Object.keys(WIDTHS).includes(width) ? width : 'normal',
      },
    ];
  });
  const sort = list(view.filters.sort)
    .filter((item) => known.get(item?.field)?.sortable)
    .map(({ field, descending }) => ({
      field,
      descending: descending === true,
    }));
  const start = startState(entity);
  return {
    state: {
      entity,
      filters,
      columns: columns.length ? columns : start.columns,
      sort,
      size: SIZES.includes(view.filters.size) ? view.filters.size : start.size,
    },
    missing: Array.from(missing),
  };
};
