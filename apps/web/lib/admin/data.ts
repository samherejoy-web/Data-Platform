import useSWR, { mutate } from 'swr';
import { type RequestError, core, staffData } from './request';

/**
 * Data of the core service. `path` is the part after /v1/admin. With null, there is no request.
 * `every` gives the time in ms until the next request. With 0, there is none.
 */
export const useCore = <T>(
  path: string | null,
  every: (data?: T) => number = () => 0
) =>
  useSWR<T, RequestError>(path, (url: string) => core<T>(url), {
    keepPreviousData: true,
    refreshInterval: every,
  });

/** Data of a staff route of the web app. */
export const useStaffData = <T>(path: string | null) =>
  useSWR<T, RequestError>(
    path && `staff:${path}`,
    () => staffData<T>(path as string),
    { keepPreviousData: true }
  );

/** Loads all data again whose path starts with `path`, also for the tabs that are not open now. */
export const reloadCore = (path: string) =>
  mutate((key) => typeof key === 'string' && key.startsWith(path));

/** Gives the name of a staff member for an ID. An ID without a name stays as it is. */
export const useNames = () => {
  const { data: people = [] } =
    useStaffData<{ id: string; name: string }[]>('/names');
  return {
    people,
    nameOf: (id: string) =>
      id.startsWith('command:')
        ? `${id.slice('command:'.length)} (terminal)`
        : (people.find((person) => person.id === id)?.name ?? id),
  };
};
