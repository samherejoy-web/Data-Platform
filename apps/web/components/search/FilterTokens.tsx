import { XMarkIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import { Button } from '@/components/ui/button';
import { type Node, type SearchField, isRule } from '@/lib/search/state';
import { useFilterText } from './text';

/** The filters as tokens. A click on a token edits it. */
export const FilterTokens = ({
  filters,
  fields,
  onEdit,
  onRemove,
  onAdd,
  onClear,
}: {
  filters: Node[];
  fields: SearchField[];
  onEdit: (index: number) => void;
  onRemove: (index: number) => void;
  onAdd: () => void;
  onClear: () => void;
}) => {
  const { t } = useTranslation('common');
  const { textOf } = useFilterText(fields);
  return (
    <ul
      aria-label={t('search-filters')}
      className="flex min-w-0 flex-wrap items-center gap-2"
    >
      {filters.map((node, index) => {
        const text = textOf(node);
        const excluded = isRule(node) && node.exclude;
        return (
          <li
            key={index}
            className={cn(
              'flex min-w-0 max-w-full items-center rounded-[7px] border bg-p2',
              excluded ? 'border-no text-no' : 'border-ln'
            )}
          >
            {isRule(node) ? (
              <button
                type="button"
                onClick={() => onEdit(index)}
                className="min-w-0 truncate rounded-[7px] px-2.5 py-1.5 !-outline-offset-2 hover:underline"
              >
                {text}
              </button>
            ) : (
              // A group comes from a sentence or a saved view. It can only be removed.
              <span className="min-w-0 truncate px-2.5 py-1.5" title={text}>
                {text}
              </span>
            )}
            <button
              type="button"
              aria-label={t('search-remove-filter', { filter: text })}
              onClick={() => onRemove(index)}
              className="rounded-[7px] p-1.5 text-mut !-outline-offset-2 hover:text-ink"
            >
              <XMarkIcon className="size-4" aria-hidden="true" />
            </button>
          </li>
        );
      })}
      <li>
        <Button onClick={onAdd}>{t('search-add-filter')}</Button>
      </li>
      {filters.length > 0 && (
        <li>
          <Button variant="ghost" onClick={onClear}>
            {t('search-clear')}
          </Button>
        </li>
      )}
    </ul>
  );
};
