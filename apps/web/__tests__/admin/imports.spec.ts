import {
  type TargetField,
  changeItem,
  itemsOf,
  lookupOf,
  lookupText,
  newItem,
  reasonOf,
  showSize,
  transformsOf,
  uploadFile,
} from '@/lib/admin/imports';

const field = (key: string, type = 'text'): TargetField => ({
  key,
  label: key,
  entity: 'person',
  type,
});
const fields = [field('title'), field('birthday', 'date'), field('country')];
const answer = (status: number, body?: unknown) =>
  new Response(body ? JSON.stringify(body) : null, { status });

describe('the upload', () => {
  const batch = { id: 'b1', part_bytes: 4 };
  const file = new Blob(['aaaabbbbcc']);
  const fetchMock = jest.fn();
  const sent = () =>
    fetchMock.mock.calls.map(([url]) => String(url).split('/imports/')[1]);

  beforeEach(() => {
    fetchMock.mockReset();
    global.fetch = fetchMock;
  });

  it('sends all parts and then ends the upload', async () => {
    const texts: Record<string, string> = {};
    fetchMock.mockImplementation(async (url: string, init: RequestInit) => {
      if (init.body) texts[url.slice(-1)] = await (init.body as Blob).text();
      return answer(204);
    });
    const progress: number[] = [];
    await uploadFile(file, batch, (share) => progress.push(share), {
      pause: 0,
    });
    expect(texts).toEqual({ 1: 'aaaa', 2: 'bbbb', 3: 'cc' });
    expect(sent().at(-1)).toBe('b1/complete');
    expect(progress.at(-1)).toBe(1);
  });

  it('sends only the failed part again', async () => {
    let faults = 2;
    fetchMock.mockImplementation(async (url: string) => {
      if (!url.endsWith('/parts/2') || !faults) return answer(204);
      faults -= 1;
      if (faults) throw new TypeError('offline');
      return answer(502, { error: { code: 'core_unavailable', message: '' } });
    });
    await uploadFile(file, batch, () => undefined, { pause: 0 });
    expect(sent().filter((path) => path === 'b1/parts/2')).toHaveLength(3);
    expect(sent().filter((path) => path === 'b1/parts/1')).toHaveLength(1);
  });

  it('stops when the server refuses a part', async () => {
    fetchMock.mockImplementation(async () =>
      answer(409, { error: { code: 'wrong_status', message: 'Too late' } })
    );
    await expect(
      uploadFile(file, batch, () => undefined, { pause: 0 })
    ).rejects.toThrow('Too late');
    expect(sent()).not.toContain('b1/complete');
  });

  it('sends only the missing parts after a fault, and then ends the upload', async () => {
    let offline = true;
    fetchMock.mockImplementation(async (url: string) => {
      if (offline && url.endsWith('/parts/3')) throw new TypeError('offline');
      return answer(204);
    });
    const parts = new Set<number>();
    const options = { pause: 0, sent: parts };
    await expect(
      uploadFile(file, batch, () => undefined, options)
    ).rejects.toMatchObject({ status: 0 });
    expect(Array.from(parts).sort()).toEqual([1, 2]);

    offline = false;
    fetchMock.mockClear();
    const progress: number[] = [];
    await uploadFile(file, batch, (share) => progress.push(share), options);
    expect(sent()).toEqual(['b1/parts/3', 'b1/complete']);
    expect(progress).toEqual([2 / 3, 1]);
  });

  it('repeats the end of the upload, and sees that the server did accept it', async () => {
    let ends = 0;
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith('/complete')) {
        ends += 1;
        // The server accepted the first request, but its answer did not arrive.
        if (ends === 1) throw new TypeError('offline');
        return answer(409, { error: { code: 'wrong_status', message: '' } });
      }
      return url.endsWith('/b1')
        ? answer(200, { status: 'mapping' })
        : answer(204);
    });
    await uploadFile(file, batch, () => undefined, { pause: 0 });
    expect(ends).toBe(2);
    expect(sent().at(-1)).toBe('b1');
  });

  it('sends all parts again when the server does not have them', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.endsWith('/complete')
        ? answer(409, { error: { code: 'parts_missing', message: 'Lost' } })
        : answer(204)
    );
    const parts = new Set<number>();
    await expect(
      uploadFile(file, batch, () => undefined, { pause: 0, sent: parts })
    ).rejects.toThrow('Lost');
    expect(parts.size).toBe(0);
  });

  it('waits for the time that the server gives', async () => {
    const waits: unknown[] = [];
    const timer = jest.spyOn(global, 'setTimeout').mockImplementation(((
      done: () => void,
      ms: number
    ) => {
      waits.push(ms);
      queueMicrotask(done);
    }) as never);
    let busy = true;
    fetchMock.mockImplementation(async (url: string) => {
      if (!busy || !url.endsWith('/parts/2')) return answer(204);
      busy = false;
      return new Response('{"error":{"code":"too_many_requests"}}', {
        status: 429,
        headers: { 'retry-after': '40' },
      });
    });
    await uploadFile(file, batch, () => undefined, { pause: 1 });
    timer.mockRestore();
    expect(waits).toEqual([40_000]);
  });

  it('stops without more requests when the page closes', async () => {
    const stop = new AbortController();
    fetchMock.mockImplementation(async () => {
      stop.abort();
      return answer(204);
    });
    await expect(
      uploadFile(file, batch, () => undefined, {
        pause: 0,
        signal: stop.signal,
      })
    ).rejects.toThrow();
    expect(sent().length).toBeLessThanOrEqual(3);
    expect(sent()).not.toContain('b1/complete');
  });
});

describe('the mapping', () => {
  it('has one item for each column and keeps the constants', () => {
    const saved = { ...newItem(1, 'map'), key: 'title' };
    const constant = { ...newItem(null, 'constant'), key: 'country' };
    const columns = [{ position: 0 }, { position: 1 }] as never;
    expect(itemsOf({ columns, mapping: [constant, saved] })).toEqual([
      newItem(0, 'ignore'),
      saved,
      constant,
    ]);
  });

  it('removes the options that have no meaning after a change', () => {
    const date = {
      ...newItem(0, 'map'),
      key: 'birthday',
      transform: 'date_dmy' as const,
    };
    expect(changeItem(date, { key: 'title' }, fields).transform).toBe('none');
    const lookup = {
      ...date,
      key: 'title',
      transform: 'lookup' as const,
      argument: { a: 'b' },
    };
    expect(changeItem(lookup, { action: 'join' }, fields)).toMatchObject({
      key: 'title',
      transform: 'none',
      argument: null,
    });
    expect(changeItem(lookup, { action: 'ignore' }, fields)).toEqual(
      newItem(0, 'ignore')
    );
    expect(changeItem(lookup, { transform: 'none' }, fields).argument).toBe(
      null
    );
  });

  it('gives only the options that fit the field', () => {
    const names = (key: string) =>
      transformsOf(fields.find((item) => item.key === key)).map(([n]) => n);
    expect(names('title')).toEqual(['none', 'lookup']);
    expect(names('birthday')).toContain('date_dmy');
    expect(names('country')).toContain('country_default');
  });

  it('reads and writes a lookup as text', () => {
    const values = { IN: 'India', x: 'a = b' };
    expect(lookupOf(lookupText(values))).toEqual(values);
    expect(lookupOf('no pair\n = empty\nUK=')).toEqual({ UK: '' });
  });
});

it('shows sizes and reasons', () => {
  expect(showSize(999)).toBe('999 B');
  expect(showSize(1_500_000)).toBe('1.5 MB');
  expect(showSize(5 * 1024 ** 3)).toBe('5.4 GB');
  expect(reasonOf('empty')).toBe('The file has no rows.');
  expect(reasonOf('new_code')).toBe('new_code');
});
