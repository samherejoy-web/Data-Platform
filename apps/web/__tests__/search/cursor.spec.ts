import { RequestError } from '@/lib/admin/request';
import { SearchCursor } from '@/lib/search/cursor';

const fault = (status: number, code: string) =>
  new RequestError(status, code, 'Run the search again.');

describe('the cursor of a search', () => {
  it('is the same for all pages, also for page 1 the second time', async () => {
    const cursor = new SearchCursor();
    const find = jest.fn(async (value: string | null) => ({
      cursor: value ?? 'a',
    }));
    await cursor.run(find);
    await cursor.run(find);
    await cursor.run(find);
    expect(find.mock.calls).toEqual([[null], ['a'], ['a']]);
  });

  it('is one, also when two requests start together', async () => {
    const cursor = new SearchCursor();
    let made = 0;
    const find = jest.fn(async (value: string | null) => ({
      cursor: value ?? `new${++made}`,
    }));
    const results = await Promise.all([cursor.run(find), cursor.run(find)]);
    expect(results.map((result) => result.cursor)).toEqual(['new1', 'new1']);
  });

  it('does not stay blocked after a fault', async () => {
    const cursor = new SearchCursor();
    const down = async () => {
      throw fault(503, 'search_unavailable');
    };
    const good = jest.fn(async () => ({ cursor: 'a' }));
    const first = cursor.run(down);
    const second = cursor.run(good);
    await expect(first).rejects.toMatchObject({ status: 503 });
    await second;
    expect(good).toHaveBeenCalledWith(null);
  });

  it.each([
    [410, 'search_expired'],
    // A new version of the service does not know the old form.
    [400, 'invalid_cursor'],
  ])('is new after %i %s', async (status, code) => {
    const cursor = new SearchCursor();
    await cursor.run(async () => ({ cursor: 'old' }));
    const find = jest.fn(async (value: string | null) => {
      if (value === 'old') throw fault(status, code);
      return { cursor: value ?? 'new' };
    });
    expect(await cursor.run(find)).toEqual({ cursor: 'new' });
    await cursor.run(find);
    expect(find.mock.calls).toEqual([['old'], [null], ['new']]);
  });

  it('belongs to one search', () => {
    expect(new SearchCursor().id).not.toBe(new SearchCursor().id);
  });
});
