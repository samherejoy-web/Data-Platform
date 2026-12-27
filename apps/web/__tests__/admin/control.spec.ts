import {
  type Gates,
  MAX_PART_BYTES,
  MAX_PART_LINES,
  changesOfGates,
  partsOf,
  sumOf,
} from '@/lib/admin/control';

describe('a long file goes in parts', () => {
  it('keeps each line one time and in order', () => {
    const lines = Array.from({ length: 25_000 }, (_, i) => `p${i}@a.example`);
    const parts = partsOf(`\uFEFF${lines.join('\r\n')}`);
    expect(parts.map(({ first }) => first)).toEqual([0, 10_000, 20_000]);
    expect(parts.flatMap((part) => part.lines)).toEqual(lines);
  });

  it('keeps each part below the limits', () => {
    // Two bytes for each character.
    const parts = partsOf(Array(9_000).fill('ü'.repeat(200)).join('\n'));
    expect(parts.length).toBeGreaterThan(1);
    for (const { lines } of parts) {
      expect(lines.length).toBeLessThanOrEqual(MAX_PART_LINES);
      expect(Buffer.byteLength(lines.join('\n'))).toBeLessThanOrEqual(
        MAX_PART_BYTES
      );
    }
  });

  it('gives the line numbers of the full file', () => {
    const answer = { added: 2, already: 1, refused: 1, refused_lines: [3] };
    expect(
      sumOf([
        { first: 0, answer },
        { first: 10_000, answer },
      ])
    ).toEqual({
      added: 4,
      already: 2,
      refused: 2,
      refused_lines: [3, 10_003],
    });
  });
});

it('shows each change of the markets as a sentence', () => {
  const before: Gates = {
    open: [
      { country: 'IN', field_class: 'all', plans: null },
      { country: 'US', field_class: 'all', plans: null },
    ],
    refused_buyers: ['DE'],
  };
  const after: Gates = {
    open: [
      { country: 'IN', field_class: 'all', plans: null },
      { country: 'US', field_class: 'email', plans: ['growth'] },
    ],
    refused_buyers: ['FR'],
  };
  expect(changesOfGates(before, before)).toEqual([]);
  expect(changesOfGates(before, after)).toEqual([
    'Opens United States (emails, growth)',
    'Closes United States (emails and phones, all plans)',
    'Refuses buyers in France',
    'Accepts buyers in Germany',
  ]);
});
