import useSWRInfinite from 'swr/infinite';
import type { Paged } from '@/lib/admin/control';
import { type RequestError, core } from '@/lib/admin/request';

/** A list of the core service, with older rows on demand. `path` has no `before`. */
export const usePages = <Row>(path: string | null) => {
  const { data, error, mutate, setSize, isValidating } = useSWRInfinite<
    Paged<Row>,
    RequestError
  >(
    (index, last) => {
      if (path === null || (last && last.next_before === null)) return null;
      const before = index && last ? `before=${last.next_before}` : '';
      return `${path}${before && (path.includes('?') ? '&' : '?')}${before}`;
    },
    (url: string) => core<Paged<Row>>(url)
  );
  return {
    rows: data?.flatMap(({ rows }) => rows) ?? [],
    loaded: data !== undefined,
    error,
    busy: isValidating,
    more: Boolean(data?.length && data[data.length - 1].next_before !== null),
    loadMore: () => void setSize((size) => size + 1),
    reload: () => mutate(),
  };
};
