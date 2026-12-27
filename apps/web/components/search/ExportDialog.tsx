import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useEffect, useRef, useState } from 'react';
import { reloadCredits } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { RequestError, textOf } from '@/lib/admin/request';
import {
  type ExportBody,
  createExport,
  newKey,
  priceExport,
} from '@/lib/money/api';
import {
  type SearchState,
  type SearchField,
  inOrder,
  toFilters,
} from '@/lib/search/state';

const LIMIT = 25_000;
const WAIT_MS = 400;

type Price = { query: string; records: number; credits: number; left: number };

const Content = ({
  teamId,
  state,
  fields,
  ids,
  total,
  onClose,
}: {
  teamId: string;
  state: SearchState;
  fields: SearchField[];
  /** The selected rows. An empty list means the first results. */
  ids: string[];
  total: number;
  onClose: () => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const router = useRouter();
  const [count, setCount] = useState(`${Math.min(total, 1000)}`);
  const [format, setFormat] = useState('csv');
  const [uncertain, setUncertain] = useState(false);
  const [price, setPrice] = useState<Price>();
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const key = useRef(newKey());

  const number = /^\d+$/.test(count.trim()) ? Number(count) : NaN;
  const goodCount = ids.length > 0 || (number >= 1 && number <= LIMIT);
  const byKey = new Map(fields.map((field) => [field.key, field]));
  const shown = inOrder(state.columns).flatMap(({ key: name }) => {
    const field = byKey.get(name);
    return field?.visible ? [field] : [];
  });
  const columns = shown
    .filter(({ can_export }) => can_export)
    .map(({ key: name }) => name);
  const missing = shown.filter(({ can_export }) => !can_export);
  const body: ExportBody = {
    entity: state.entity,
    ...(ids.length
      ? { ids }
      : { filters: toFilters(state.filters), sort: state.sort, count: number }),
    columns,
    allow_unknown: uncertain,
  };
  const good = goodCount && columns.length > 0;
  const query = JSON.stringify(body);
  const known = price?.query === query ? price : undefined;
  const show = (value: number) => value.toLocaleString(i18n.language);

  useEffect(() => {
    key.current = newKey();
    setProblem('');
    if (!good) return;
    let current = true;
    // The person can still write the number.
    const timer = setTimeout(() => {
      priceExport(teamId, JSON.parse(query))
        .then(
          (answer) =>
            current &&
            setPrice({
              query,
              records: answer.records,
              credits: answer.max_credits,
              left: answer.available,
            })
        )
        .catch((error) => current && setProblem(textOf(error)));
    }, WAIT_MS);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [teamId, query, good, round]);

  // The format is a part of the order, but not of the price.
  useEffect(() => {
    key.current = newKey();
  }, [format]);

  const submit = async () => {
    if (!known) return;
    setBusy(true);
    setProblem('');
    try {
      await createExport(teamId, {
        ...body,
        key: key.current,
        format,
        max_credits: known.credits,
      });
      void reloadCredits(teamId);
      toast.success(t('export-started'));
      await router.push(`/teams/${router.query.slug}/exports`);
    } catch (error) {
      setBusy(false);
      if (error instanceof RequestError && error.code === 'price_changed') {
        // The person must see the new price before the next try.
        toast.error(textOf(error));
        setPrice(undefined);
        setRound((old) => old + 1);
      } else setProblem(textOf(error));
    }
  };

  return (
    <div className="grid gap-4">
      {ids.length === 0 && (
        <Field
          label={t('export-count')}
          hint={t('export-count-hint', { number: show(LIMIT) })}
          error={!goodCount && t('export-count-error', { number: show(LIMIT) })}
        >
          {(props) => (
            <Input
              {...props}
              inputMode="numeric"
              value={count}
              onChange={({ target }) => setCount(target.value)}
            />
          )}
        </Field>
      )}
      <Field label={t('export-format')}>
        {(props) => (
          <Select
            {...props}
            value={format}
            onChange={({ target }) => setFormat(target.value)}
          >
            {/* eslint-disable i18next/no-literal-string -- names of formats */}
            <option value="csv">CSV</option>
            <option value="xlsx">Excel</option>
            <option value="json">JSON</option>
            {/* eslint-enable i18next/no-literal-string */}
          </Select>
        )}
      </Field>
      <Checkbox
        label={t('allow-uncertain')}
        checked={uncertain}
        onChange={({ target }) => setUncertain(target.checked)}
      />
      <p className="text-mut">
        {t('export-columns', { count: columns.length })}
        {missing.length > 0 && (
          <span className="block">
            {t('export-missing', {
              names: missing.map(({ label }) => label).join(', '),
            })}
          </span>
        )}
      </p>
      <div role="status">
        {good && !problem && (
          <p className="text-lg font-semibold tabular-nums">
            {known
              ? t('price-most', {
                  count: known.credits,
                  number: show(known.credits),
                })
              : t('price-loading')}
          </p>
        )}
        {known && !problem && (
          <p className="text-mut">
            {t('export-price-hint', {
              records: show(known.records),
              left: show(known.left),
            })}
          </p>
        )}
      </div>
      {problem && (
        <p role="alert" className="text-no">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button
          variant="primary"
          disabled={!known}
          busy={busy}
          onClick={() => void submit()}
        >
          {t('export-start')}
        </Button>
      </div>
    </div>
  );
};

/** Shows the highest price of an export, and starts it. */
export const ExportDialog = ({
  open,
  onClose,
  ...props
}: { open: boolean } & Parameters<typeof Content>[0]) => {
  const { t } = useTranslation('common');
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={
        props.ids.length
          ? t('export-title-selected', { count: props.ids.length })
          : t('export-title')
      }
      closeLabel={t('close')}
    >
      <Content {...props} onClose={onClose} />
    </Dialog>
  );
};
