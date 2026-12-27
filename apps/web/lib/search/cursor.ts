import { RequestError } from '@/lib/admin/request';

/** The service does not have this place in time now, or does not know the form of the cursor. */
const isOld = (error: unknown) =>
  error instanceof RequestError &&
  (error.code === 'search_expired' || error.code === 'invalid_cursor');

let count = 0;

/**
 * The place in time of one search. Each request of the search uses it, also for page 1 and after a
 * change of the columns. So no row moves to a different page. A new search has a new object.
 */
export class SearchCursor {
  readonly id = ++count;
  private value: string | null = null;
  private opening: Promise<unknown> | null = null;

  async run<T extends { cursor: string }>(
    find: (cursor: string | null) => Promise<T>
  ): Promise<T> {
    // A different request opens the search now. If it fails, this one opens it.
    while (this.value === null && this.opening)
      await this.opening.catch(() => undefined);
    const used = this.value;
    if (used !== null) {
      try {
        return await find(used);
      } catch (error) {
        if (!isOld(error)) throw error;
        // The page was open for a long time. A new search gives new places to the rows.
        if (this.value === used) this.value = null;
        return this.run(find);
      }
    }
    const opening = find(null);
    this.opening = opening;
    try {
      const result = await opening;
      this.value = result.cursor;
      return result;
    } finally {
      this.opening = null;
    }
  }
}
