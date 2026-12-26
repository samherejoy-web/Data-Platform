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
    await uploadFile(file, batch, (share) => progress.push(share), 0);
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
    await uploadFile(file, batch, () => undefined, 0);
    expect(sent().filter((path) => path === 'b1/parts/2')).toHaveLength(3);
    expect(sent().filter((path) => path === 'b1/parts/1')).toHaveLength(1);
  });

  it('stops when the server refuses a part', async () => {
    fetchMock.mockImplementation(async () =>
      answer(409, { error: { code: 'wrong_status', message: 'Too late' } })
    );
    await expect(uploadFile(file, batch, () => undefined, 0)).rejects.toThrow(
      'Too late'
    );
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
