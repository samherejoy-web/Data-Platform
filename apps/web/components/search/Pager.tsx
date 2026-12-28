import { useTranslation } from 'next-i18next';
import { Select } from '@/components/ui/input';
import { RESULT_LIMIT, SIZES, nearPages, pageCount } from '@/lib/search/state';

export const Pager = ({
  page,
  size,
  total,
  onPage,
  onSize,
}: {
  page: number;
  size: number;
  total: number;
  onPage: (page: number) => void;
  onSize: (size: number) => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const count = pageCount(total, size);
  const n = (value: number) => value.toLocaleString(i18n.language);
  const button =
    'min-w-9 rounded-[7px] px-2.5 py-1.5 tabular-nums text-ink hover:bg-p2 disabled:opacity-40 aria-[current=page]:bg-ac aria-[current=page]:font-semibold aria-[current=page]:text-on';
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-mut">
      <span className="tabular-nums">
        {t('search-range', {
          from: n(total ? (page - 1) * size + 1 : 0),
          to: n(Math.min(page * size, total)),
        })}
      </span>
      <label className="flex items-center gap-2">
        {t('search-rows')}
        <Select
          className="!w-auto"
          // Without this, the name of the control also has all numbers.
          aria-label={t('search-rows')}
          value={size}
          onChange={(event) => onSize(Number(event.target.value))}
        >
          {SIZES.map((item) => (
            <option key={item}>{item}</option>
          ))}
        </Select>
      </label>
      <nav
        aria-label={t('search-pages')}
        className="flex flex-wrap items-center gap-1 sm:ml-auto"
      >
        <button
          type="button"
          className={button}
          aria-label={t('search-previous')}
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
        >
          ‹
        </button>
        {nearPages(page, count).map((item, index) =>
          item === null ? (
            <span key={`gap-${index}`}>…</span>
          ) : (
            <button
              key={item}
              type="button"
              className={button}
              aria-current={item === page ? 'page' : undefined}
              onClick={() => onPage(item)}
            >
              {n(item)}
            </button>
          )
        )}
        <button
          type="button"
          className={button}
          aria-label={t('search-next')}
          disabled={page >= count}
          onClick={() => onPage(page + 1)}
        >
          ›
        </button>
      </nav>
      {page === count && total >= RESULT_LIMIT && (
        <p className="w-full">
          {t('search-limit', { limit: n(RESULT_LIMIT) })}
        </p>
      )}
    </div>
  );
};
