import { useTranslation } from 'next-i18next';
import useSWR from 'swr';
import { readTree } from '@/lib/search/api';
import {
  ANYWHERE,
  CENTRE,
  COMPANY,
  type Node,
  type Op,
  type SearchField,
  TREE,
  isRule,
} from '@/lib/search/state';

export const useOpText = () => {
  const { t } = useTranslation('common');
  const texts: Record<Op, string> = {
    is: t('search-op-is'),
    contains: t('search-op-contains'),
    phrase: t('search-op-phrase'),
    starts_with: t('search-op-starts'),
    known: t('search-op-known'),
    unknown: t('search-op-unknown'),
    between: t('search-op-between'),
    before: t('search-op-before'),
    after: t('search-op-after'),
  };
  return (op: Op) => texts[op];
};

/** The fields in their groups. The groups have the order of their first field. */
export const groupsOf = (fields: SearchField[]) => {
  const groups = new Map<string, SearchField[]>();
  for (const field of fields)
    groups.set(field.group, [...(groups.get(field.group) ?? []), field]);
  return Array.from(groups);
};

const SHOWN = 3;

const companiesIn = (nodes: Node[]): string[] =>
  nodes.flatMap((node) => {
    if (!isRule(node))
      return companiesIn([...(node.all ?? []), ...(node.any ?? [])]);
    return [COMPANY, TREE].includes(node.field) ? node.values : [];
  });

/** The names of the companies in the filters. A filter has only their IDs. */
const useCompanyNames = (teamId: string, filters: Node[]) => {
  const ids = Array.from(new Set(companiesIn(filters)))
    .slice(0, 20)
    .sort();
  const { data } = useSWR(
    ids.length ? ['company-names', teamId, ids.join()] : null,
    async () =>
      Object.fromEntries(
        await Promise.all(
          ids.map((id) =>
            readTree(teamId, id)
              .then(({ company }) => [id, company.name])
              .catch(() => [id, null])
          )
        )
      ) as Record<string, string | null>
  );
  return data ?? {};
};

/** The text of one filter, for its token. */
export const useFilterText = (
  fields: SearchField[],
  teamId: string,
  filters: Node[]
) => {
  const { t } = useTranslation('common');
  const companies = useCompanyNames(teamId, filters);
  const opText = useOpText();
  const labels = new Map(fields.map(({ key, label }) => [key, label]));
  const special: Record<string, string> = {
    [ANYWHERE]: t('search-anywhere'),
    [COMPANY]: t('filter-company'),
    [TREE]: t('filter-company-tree'),
    [CENTRE]: t('filter-centre'),
  };
  const nameOf = (key: string) => special[key] ?? labels.get(key) ?? key;
  const valueOf = (field: string, value: string) => {
    if (field === CENTRE)
      return value === 'in_house' ? t('centre-in-house') : t('centre-service');
    if (field === COMPANY || field === TREE)
      return companies[value] ?? t('filter-one-company');
    return value;
  };
  const boolean = new Set(
    fields.filter(({ type }) => type === 'boolean').map(({ key }) => key)
  );

  const textOf = (node: Node): string => {
    if (!isRule(node)) {
      const [parts, word] = node.any?.length
        ? [node.any, t('search-or')]
        : [node.all ?? [], t('search-and')];
      return parts.map((part) => `(${textOf(part)})`).join(` ${word} `);
    }
    const { field, op, values, exclude, match } = node;
    const shown = boolean.has(field)
      ? values.map((value) =>
          value === 'true' ? t('search-yes') : t('search-no')
        )
      : values.map((value) => valueOf(field, value));
    const word = match === 'all' ? t('search-and') : t('search-or');
    let end = shown.slice(0, SHOWN).join(` ${word} `);
    if (op === 'between') {
      const [low, high] = values;
      end =
        low && high
          ? `${low} – ${high}`
          : low
            ? t('search-min', { value: low })
            : t('search-max', { value: high });
    } else if (shown.length > SHOWN) end += ` +${shown.length - SHOWN}`;
    const not = exclude ? `${t('search-not')} ` : '';
    return `${nameOf(field)} ${not}${opText(op)} ${end}`.trim();
  };
  return { textOf, nameOf };
};
