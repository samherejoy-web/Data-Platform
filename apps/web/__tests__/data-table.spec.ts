import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { DataTable } from '@/components/ui/data-table';

const render = (props: object) =>
  renderToStaticMarkup(
    createElement(DataTable<any>, {
      label: 'People',
      columns: [{ key: 'name', header: 'Name' }],
      rows: [{ name: 'Meera Rao' }],
      rowKey: ({ name }) => name,
      ...props,
    })
  );

it.each([
  ['with rows', {}],
  ['without rows', { rows: [] }],
])(
  'keeps one status element outside the busy area: %s',
  (_name, props: object) => {
    for (const loading of [false, true]) {
      const html = render({ ...props, loading });
      const status = /role="status"[^>]*>([^<]*)</.exec(html);
      expect(status?.[1]).toBe(loading ? 'Loading…' : '');
      expect(html.indexOf('role="status"')).toBeLessThan(
        html.indexOf('aria-busy')
      );
      // The visible text is for the eyes only, so a screen reader reads it one time.
      const other = html.split('role="status"').slice(2);
      expect(other).toEqual([]);
    }
  }
);

it('shows all of a long value in a column with `wrap`', () => {
  const columns = [{ key: 'name', header: 'Name', wrap: true }];
  expect(render({})).toContain(' truncate');
  expect(render({ columns })).not.toContain(' truncate');
  expect(render({ columns })).toContain('[overflow-wrap:anywhere]');
});

it('gives the scroll area and the table different names', () => {
  const html = render({});
  expect(html).toContain('aria-label="People, scroll area"');
  expect(html).toContain('<table aria-label="People"');
});
