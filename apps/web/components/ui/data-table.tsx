import cn from 'classnames';
import type { ReactNode } from 'react';
import { PageState } from './page-state';

export type Sort = { key: string; direction: 'ascending' | 'descending' };

export type Column<Row> = {
  key: string;
  header: string;
  /** The content of the cell. Without it, the cell shows `row[key]`. */
  cell?: (row: Row) => ReactNode;
  sortable?: boolean;
  /** Use `end` for numbers. */
  align?: 'start' | 'end';
  /** For a name or an email. A long value uses more lines, so a person can read all of it. */
  wrap?: boolean;
};

export type DataTableProps<Row> = {
  /** The name of the table for a screen reader. */
  label: string;
  /** The name of the area that scrolls sideways. */
  scrollLabel?: string;
  columns: Column<Row>[];
  /** One page of rows, in the correct order. The table does not sort them. */
  rows: Row[];
  rowKey: (row: Row) => string | number;
  loading?: boolean;
  loadingLabel?: string;
  /** Shown when there are no rows. A text or a PageState. */
  empty?: ReactNode;
  /** Shown in place of the rows. A text or a PageState. */
  error?: ReactNode;
  sort?: Sort | null;
  onSort?: (sort: Sort) => void;
};

const contentOf = <Row,>({ key, cell }: Column<Row>, row: Row) =>
  cell ? cell(row) : (row as Record<string, ReactNode>)[key];

const stateOf = (kind: 'empty' | 'error', content: ReactNode) =>
  typeof content === 'string' ? (
    <PageState kind={kind} title={content} />
  ) : (
    content
  );

/** A table for a maximum of 100 rows. On a small screen it scrolls in its own area. */
export const DataTable = <Row,>({
  label,
  columns,
  rows,
  rowKey,
  scrollLabel = `${label}, scroll area`,
  loading = false,
  loadingLabel = 'Loading…',
  empty = 'No records',
  error,
  sort,
  onSort,
}: DataTableProps<Row>) => {
  const shownRows = error ? [] : rows;
  const edge = 'sticky left-0 border-r max-sm:max-w-[46vw]';

  const headerOf = ({ key, header, sortable, align }: Column<Row>) => {
    if (!sortable || !onSort) return header;
    const current = sort?.key === key ? sort.direction : null;
    return (
      <button
        type="button"
        className={cn(
          'inline-flex rounded py-1 !-outline-offset-2 hover:text-ink',
          // The arrow goes before the text, so the text stays above the numbers.
          align === 'end' && 'flex-row-reverse'
        )}
        onClick={() =>
          onSort({
            key,
            direction: current === 'ascending' ? 'descending' : 'ascending',
          })
        }
      >
        {header}
        <span aria-hidden="true" className="w-4 text-center">
          {current && (current === 'ascending' ? '↑' : '↓')}
        </span>
      </button>
    );
  };

  return (
    <div className="relative min-w-0 border-y border-ln">
      {/* This element is always here, so a screen reader sees each change of its text. */}
      <p role="status" className="sr-only">
        {loading ? loadingLabel : ''}
      </p>
      <div aria-busy={loading}>
        {loading && rows.length > 0 && (
          <div
            aria-hidden="true"
            className="absolute inset-x-0 top-0 z-10 h-0.5 overflow-hidden"
          >
            <span className="block h-full w-1/3 animate-ui-slide bg-act motion-reduce:w-full" />
          </div>
        )}
        {/* The keyboard can scroll this area, so it can have the focus. */}
        <div
          role="region"
          aria-label={scrollLabel}
          tabIndex={0}
          // `relative` keeps a hidden text for a screen reader inside this area.
          className="relative overflow-x-auto !-outline-offset-2"
        >
          <table
            aria-label={label}
            className="w-full border-separate border-spacing-0 text-left"
          >
            <thead>
              <tr>
                {columns.map((column, index) => (
                  <th
                    key={column.key}
                    scope="col"
                    aria-sort={
                      column.sortable && onSort
                        ? sort?.key === column.key
                          ? sort.direction
                          : 'none'
                        : undefined
                    }
                    className={cn(
                      'h-[38px] whitespace-nowrap border-ln bg-p1 px-3.5 text-sm font-medium text-mut',
                      column.align === 'end' && 'text-right',
                      index === 0 && edge
                    )}
                  >
                    {headerOf(column)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shownRows.map((row) => (
                <tr key={rowKey(row)} className="group">
                  {columns.map((column, index) => (
                    <td
                      key={column.key}
                      className={cn(
                        'h-11 border-t border-ln px-3.5 group-hover:bg-p1',
                        !column.wrap && 'max-w-[290px] truncate',
                        column.align === 'end' && 'text-right tabular-nums',
                        index === 0 && [edge, 'bg-bg']
                      )}
                    >
                      {column.wrap ? (
                        // The column gets the width of its longest value, up to this limit.
                        <div className="w-max max-w-[290px] py-1.5 [overflow-wrap:anywhere] max-sm:max-w-[36vw]">
                          {contentOf(column, row)}
                        </div>
                      ) : (
                        contentOf(column, row)
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {error
          ? stateOf('error', error)
          : rows.length === 0 &&
            (loading ? (
              <PageState kind="loading" title={loadingLabel} silent />
            ) : (
              stateOf('empty', empty)
            ))}
      </div>
    </div>
  );
};
