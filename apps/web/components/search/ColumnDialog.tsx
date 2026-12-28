import {
  ArrowDownIcon,
  ArrowUpIcon,
  XMarkIcon,
} from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Select } from '@/components/ui/input';
import {
  type SearchField,
  type ShownColumn,
  WIDTHS,
  type Width,
  inOrder,
  moveColumn,
} from '@/lib/search/state';
import { groupsOf } from './text';

/** Selects, moves, pins and resizes the columns. Each change shows immediately. */
export const ColumnDialog = ({
  open,
  onClose,
  fields,
  columns,
  onChange,
}: {
  open: boolean;
  onClose: () => void;
  fields: SearchField[];
  columns: ShownColumn[];
  onChange: (columns: ShownColumn[]) => void;
}) => {
  const { t } = useTranslation('common');
  const usable = fields.filter(({ visible }) => visible);
  const labels = new Map(usable.map(({ key, label }) => [key, label]));
  const shown = inOrder(columns).filter(({ key }) => labels.has(key));
  const keys = new Set(shown.map(({ key }) => key));
  const change = (key: string, more: Partial<ShownColumn>) =>
    onChange(shown.map((c) => (c.key === key ? { ...c, ...more } : c)));
  const widths: Record<Width, string> = {
    narrow: t('search-narrow'),
    normal: t('search-normal'),
    wide: t('search-wide'),
  };
  const icon =
    'rounded-[7px] p-1.5 text-mut hover:bg-p2 hover:text-ink disabled:opacity-40';
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => next || onClose()}
      title={t('search-columns')}
      closeLabel={t('close')}
      footer={
        <Button variant="primary" onClick={onClose}>
          {t('search-done')}
        </Button>
      }
    >
      <ul aria-label={t('search-shown-columns')} className="grid gap-1">
        {shown.map(({ key, pinned, width }, index) => {
          const column = labels.get(key);
          return (
            <li key={key} className="flex flex-wrap items-center gap-1">
              <span className="min-w-0 flex-1 basis-32 truncate">{column}</span>
              <Checkbox
                label={t('search-pin')}
                aria-label={t('search-pin-column', { column })}
                checked={pinned}
                onChange={(event) =>
                  change(key, { pinned: event.target.checked })
                }
              />
              <Select
                aria-label={t('search-width-of', { column })}
                className="!h-8 !w-auto !px-1.5"
                value={width}
                onChange={(event) =>
                  change(key, { width: event.target.value as Width })
                }
              >
                {(Object.keys(WIDTHS) as Width[]).map((item) => (
                  <option key={item} value={item}>
                    {widths[item]}
                  </option>
                ))}
              </Select>
              {([-1, 1] as const).map((step) => {
                const Icon = step < 0 ? ArrowUpIcon : ArrowDownIcon;
                return (
                  <button
                    key={step}
                    type="button"
                    className={icon}
                    disabled={shown[index + step]?.pinned !== pinned}
                    aria-label={
                      step < 0
                        ? t('search-move-up', { column })
                        : t('search-move-down', { column })
                    }
                    onClick={() => onChange(moveColumn(shown, key, step))}
                  >
                    <Icon className="size-4" aria-hidden="true" />
                  </button>
                );
              })}
              <button
                type="button"
                className={icon}
                // A table needs one column.
                disabled={shown.length === 1}
                aria-label={t('search-hide-column', { column })}
                onClick={() => onChange(shown.filter((c) => c.key !== key))}
              >
                <XMarkIcon className="size-4" aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>
      <Select
        aria-label={t('search-add-column')}
        className="mt-3"
        value=""
        // The core service accepts 100 columns, and three of them can be links.
        disabled={shown.length >= 97}
        onChange={(event) =>
          event.target.value &&
          onChange([
            ...shown,
            { key: event.target.value, pinned: false, width: 'normal' },
          ])
        }
      >
        <option value="">{t('search-add-column')}</option>
        {groupsOf(usable.filter(({ key }) => !keys.has(key))).map(
          ([group, items]) => (
            <optgroup key={group} label={group}>
              {items.map(({ key, label }) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </optgroup>
          )
        )}
      </Select>
    </Dialog>
  );
};
