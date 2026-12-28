import { useTranslation } from 'next-i18next';
import { useEffect, useRef, useState } from 'react';
import { reloadCredits } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { toast } from '@/components/ui/toast';
import { RequestError, textOf } from '@/lib/admin/request';
import { type RevealRow, newKey, priceReveal, reveal } from '@/lib/money/api';
import type { Entity, SearchField } from '@/lib/search/state';

const isContact = ({ type, visible, can_reveal }: SearchField) =>
  visible && can_reveal && (type === 'email' || type === 'phone');

const Content = ({
  teamId,
  entity,
  ids,
  fields,
  onRevealed,
  onClose,
}: {
  teamId: string;
  entity: Entity;
  ids: string[];
  fields: SearchField[];
  onRevealed: (rows: RevealRow[]) => void;
  onClose: () => void;
}) => {
  const { t, i18n } = useTranslation('common');
  const contacts = fields.filter(isContact);
  const [chosen, setChosen] = useState(() =>
    contacts.slice(0, 1).map(({ key }) => key)
  );
  const [uncertain, setUncertain] = useState(false);
  const [price, setPrice] = useState<{ query: string; credits: number }>();
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const key = useRef(newKey());
  const query = JSON.stringify([ids, chosen, uncertain]);
  const known = price?.query === query ? price.credits : undefined;

  useEffect(() => {
    // Another choice is another request.
    key.current = newKey();
    setProblem('');
    if (!chosen.length) return;
    let current = true;
    priceReveal(teamId, {
      entity,
      ids,
      fields: chosen,
      allow_unknown: uncertain,
    })
      .then(({ credits }) => current && setPrice({ query, credits }))
      .catch((error) => current && setProblem(textOf(error)));
    return () => {
      current = false;
    };
    // The query has all of the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [teamId, entity, query, round]);

  const submit = async () => {
    if (known === undefined) return;
    setBusy(true);
    setProblem('');
    try {
      const answer = await reveal(teamId, {
        entity,
        ids,
        fields: chosen,
        allow_unknown: uncertain,
        key: key.current,
        max_credits: known,
      });
      onRevealed(answer.rows);
      void reloadCredits(teamId);
      const found = answer.rows.filter(
        ({ contacts: values }) => Object.keys(values).length
      ).length;
      toast.success(
        t('reveal-done', {
          count: found,
          credits: answer.charged.toLocaleString(i18n.language),
        })
      );
      onClose();
    } catch (error) {
      if (error instanceof RequestError && error.code === 'price_changed') {
        // The person must see the new price before the next try.
        toast.error(textOf(error));
        setPrice(undefined);
        setRound((old) => old + 1);
      } else setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid gap-4">
      <fieldset>
        <legend className="mb-1 font-medium">{t('reveal-values')}</legend>
        {contacts.map(({ key: name, label }) => (
          <Checkbox
            key={name}
            label={label}
            checked={chosen.includes(name)}
            onChange={({ target }) =>
              setChosen((old) =>
                target.checked
                  ? [...old, name]
                  : old.filter((item) => item !== name)
              )
            }
          />
        ))}
        {contacts.length === 0 && (
          <p className="text-mut">{t('reveal-no-fields')}</p>
        )}
      </fieldset>
      <Checkbox
        label={t('allow-uncertain')}
        checked={uncertain}
        onChange={({ target }) => setUncertain(target.checked)}
      />
      <p role="status" className="text-lg font-semibold tabular-nums">
        {chosen.length > 0 &&
          !problem &&
          (known === undefined
            ? t('price-loading')
            : known === 0
              ? t('price-free')
              : t('price-credits', {
                  count: known,
                  number: known.toLocaleString(i18n.language),
                }))}
      </p>
      {problem && (
        <p role="alert" className="text-no">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button
          variant="primary"
          disabled={!chosen.length || known === undefined}
          busy={busy}
          onClick={() => void submit()}
        >
          {t('reveal')}
        </Button>
      </div>
    </div>
  );
};

/** Shows the price of the contact values, and then the values. */
export const RevealDialog = ({
  open,
  onClose,
  ...props
}: { open: boolean } & Parameters<typeof Content>[0]) => {
  const { t } = useTranslation('common');
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title={t('reveal-title', { count: props.ids.length })}
      closeLabel={t('close')}
    >
      <Content {...props} onClose={onClose} />
    </Dialog>
  );
};
