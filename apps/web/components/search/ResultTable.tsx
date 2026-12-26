import { GlobeAltIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import { type ReactNode, useEffect, useRef, useState } from 'react';
import { PageState } from '@/components/ui/page-state';
import type { SearchRow } from '@/lib/search/api';
import {
  type SearchField,
  type ShownColumn,
  type Sort,
  WIDTHS,
  inOrder,
  initials,
  safeUrl,
} from '@/lib/search/state';

const LinkedInIcon = () => (
  <svg viewBox="0 0 24 24" className="size-4" fill="currentColor" aria-hidden>
    <path d="M20.4 2H3.6C2.7 2 2 2.7 2 3.6v16.8c0 .9.7 1.6 1.6 1.6h16.8c.9 0 1.6-.7 1.6-1.6V3.6c0-.9-.7-1.6-1.6-1.6ZM8 19H5V9.5h3V19ZM6.5 8.2a1.7 1.7 0 1 1 0-3.5 1.7 1.7 0 0 1 0 3.5ZM19 19h-3v-4.6c0-1.1 0-2.5-1.5-2.5s-1.8 1.2-1.8 2.4V19h-3V9.5h2.9v1.3c.4-.8 1.4-1.6 2.9-1.6 3 0 3.5 2 3.5 4.6V19Z" />
  </svg>
);

/** A link to a stored address. An address that is not safe gives nothing. */
const IconLink = ({
  value,
  host,
  label,
  children,
}: {
  value: unknown;
  host?: string;
  label: string;
  children: ReactNode;
}) => {
  const href = safeUrl(value, host);
  return href ? (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={label}
      title={label}
      className="shrink-0 rounded p-1 text-mut !-outline-offset-2 hover:text-act"
    >
      {children}
    </a>
  ) : null;
};

/** The width on the screen. On a phone, a wide first column leaves room for the others. */
const widthOf = ({ width, pinned }: ShownColumn) =>
  pinned ? `min(${WIDTHS[width]}px, 46vw)` : `${WIDTHS[width]}px`;
/** The largest part of the area for the columns that stay in place. */
const PINNED_SHARE = 0.6;
const sum = (parts: string[]) => `calc(${['0px', ...parts].join(' + ')})`;

export const ResultTable = ({
  label,
  columns,
  fields,
  rows,
  sort,
  onSort,
  compact,
  loading,
  empty,
}: {
  label: string;
  columns: ShownColumn[];
  fields: SearchField[];
  rows: SearchRow[];
  sort: Sort[];
  onSort: (field: string) => void;
  compact: boolean;
  loading: boolean;
  empty: ReactNode;
}) => {
  const { t, i18n } = useTranslation('common');
  const known = new Map(fields.map((field) => [field.key, field]));
  const shown = inOrder(columns).filter(({ key }) => known.get(key)?.visible);
  const widths = shown.map(widthOf);
  const area = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(Infinity);
  useEffect(() => {
    const element = area.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setRoom(element.clientWidth));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  // The other columns need a part of the area. The first pinned column always stays in place.
  const isFixed = (index: number) =>
    shown[index].pinned &&
    (index === 0 ||
      shown
        .slice(0, index + 1)
        .reduce((total, { width }) => total + WIDTHS[width], 0) <=
        room * PINNED_SHARE);
  const isNumber = (key: string) =>
    ['integer', 'decimal'].includes(known.get(key)?.type ?? '');

  const contentOf = (key: string, { values }: SearchRow): ReactNode => {
    const value = values[key];
    const type = known.get(key)?.type;
    if (value === undefined || value === null || value === '')
      return (
        <span className="text-mut">
          <span aria-hidden="true">–</span>
          <span className="sr-only">{t('search-empty-value')}</span>
        </span>
      );
    if (key === 'full_name' || key === 'company_name') {
      const name = String(value);
      const company = key === 'company_name';
      return (
        <span className="flex min-w-0 items-center gap-1.5">
          {company && (
            <span
              aria-hidden="true"
              className="grid size-6 shrink-0 place-items-center rounded-[5px] bg-p2 text-[11px] font-semibold text-mut"
            >
              {initials(name)}
            </span>
          )}
          <span className={cn('truncate', !company && 'font-semibold')}>
            {name}
          </span>
          {company && (
            <IconLink
              value={values.website}
              label={t('search-website-of', { name })}
            >
              <GlobeAltIcon className="size-4" aria-hidden="true" />
            </IconLink>
          )}
          <IconLink
            value={
              values[company ? 'company_linkedin_url' : 'person_linkedin_url']
            }
            host="linkedin.com"
            label={t('search-linkedin-of', { name })}
          >
            <LinkedInIcon />
          </IconLink>
        </span>
      );
    }
    if (Array.isArray(value))
      return value.map((item, index) => (
        <span
          key={index}
          className="mr-1.5 rounded-[5px] bg-p2 px-2 py-0.5 text-[13px]"
        >
          {String(item)}
        </span>
      ));
    if (type === 'boolean') return value ? t('search-yes') : t('search-no');
    if (type === 'url') {
      const href = safeUrl(value);
      return href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-link !-outline-offset-2"
        >
          {String(value).replace(/^https?:\/\/(www\.)?/i, '')}
        </a>
      ) : (
        String(value)
      );
    }
    // A year has no separator.
    if (
      isNumber(key) &&
      !key.includes('year') &&
      Number.isFinite(Number(value))
    )
      return Number(value).toLocaleString(i18n.language);
    return String(value);
  };

  return (
    <div className="relative min-w-0 border-y border-ln">
      <p role="status" className="sr-only">
        {loading ? t('search-loading') : ''}
      </p>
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
        ref={area}
        role="region"
        aria-label={t('search-scroll-area')}
        aria-busy={loading}
        tabIndex={0}
        className="relative overflow-x-auto !-outline-offset-2"
      >
        <table
          aria-label={label}
          className="w-full table-fixed border-separate border-spacing-0 text-left"
          style={{ minWidth: sum(widths) }}
        >
          <thead>
            <tr>
              {shown.map((column, index) => {
                const { key } = column;
                const pinned = isFixed(index);
                const field = known.get(key) as SearchField;
                const present = sort[0]?.field === key ? sort[0] : null;
                return (
                  <th
                    key={key}
                    scope="col"
                    aria-sort={
                      field.sortable
                        ? present
                          ? present.descending
                            ? 'descending'
                            : 'ascending'
                          : 'none'
                        : undefined
                    }
                    style={{
                      width: widths[index],
                      left: pinned ? sum(widths.slice(0, index)) : undefined,
                    }}
                    className={cn(
                      'h-[38px] truncate border-ln bg-p1 px-3.5 text-sm font-medium text-mut',
                      isNumber(key) && 'text-right',
                      pinned && 'sticky z-[2] border-r',
                      // On a phone, only the first column stays in place.
                      pinned && index > 0 && 'max-sm:static'
                    )}
                  >
                    {field.sortable ? (
                      <button
                        type="button"
                        onClick={() => onSort(key)}
                        className="max-w-full truncate rounded py-1 !-outline-offset-2 hover:text-ink"
                      >
                        {field.label}
                        {present && (
                          <span aria-hidden="true">
                            {present.descending ? ' ↓' : ' ↑'}
                          </span>
                        )}
                      </button>
                    ) : (
                      field.label
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className="group">
                {shown.map(({ key }, index) => {
                  const pinned = isFixed(index);
                  return (
                    <td
                      key={key}
                      style={{
                        left: pinned ? sum(widths.slice(0, index)) : undefined,
                      }}
                      className={cn(
                        'truncate border-t border-ln px-3.5 group-hover:bg-p1',
                        compact ? 'h-8' : 'h-11',
                        isNumber(key) && 'text-right tabular-nums',
                        pinned && 'sticky z-[1] border-r bg-bg',
                        pinned && index > 0 && 'max-sm:static'
                      )}
                    >
                      {contentOf(key, row)}
                      {index === 0 && row.matched.length > 0 && !compact && (
                        <span className="block truncate text-[13px] text-mut">
                          {t('search-found-in', {
                            fields: row.matched
                              .map((item) => known.get(item)?.label ?? item)
                              .join(', '),
                          })}
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length === 0 &&
        (loading ? (
          <PageState kind="loading" title={t('search-loading')} silent />
        ) : (
          empty
        ))}
    </div>
  );
};
