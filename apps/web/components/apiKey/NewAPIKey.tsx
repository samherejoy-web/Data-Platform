import { useTranslation } from 'next-i18next';
import { type FormEvent, useState } from 'react';
import { InputWithCopyButton } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { textOf } from '@/lib/admin/request';
import {
  type ApiKey,
  SCOPES,
  type Scope,
  limitKey,
  makeKey,
} from '@/lib/apiKeys';

const MOST_CREDITS = 1_000_000;

export const useScopeNames = (): Record<Scope, string> => {
  const { t } = useTranslation('common');
  return {
    search: t('api-scope-search'),
    reveal: t('api-scope-reveal'),
    export: t('api-scope-export'),
  };
};

/** The number of a text. Null for an empty text, and undefined for a wrong one. */
export const creditsOf = (text: string) => {
  if (!text.trim()) return null;
  const value = Number(text);
  return /^\d+$/.test(text.trim()) && value <= MOST_CREDITS ? value : undefined;
};

const CreateForm = ({
  teamId,
  isOwner,
  onClose,
  onCreated,
}: {
  teamId: string;
  isOwner: boolean;
  onClose: () => void;
  onCreated: (token: string) => void;
}) => {
  const { t } = useTranslation('common');
  const names = useScopeNames();
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState<Scope[]>(['search']);
  const [credits, setCredits] = useState('');
  const [days, setDays] = useState('90');
  const [faults, setFaults] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const limit = creditsOf(credits);
    const found = {
      ...(!name.trim() && { name: t('search-name-needed') }),
      ...(!scopes.length && { scopes: t('api-key-need-scope') }),
      ...(limit === undefined && { credits: t('limit-error') }),
    };
    setFaults(found);
    if (Object.keys(found).length || limit === undefined) return;
    setBusy(true);
    try {
      const made = await makeKey(teamId, {
        name: name.trim(),
        scopes,
        daily_credits: limit,
        days: days ? Number(days) : null,
      });
      onCreated(made.token);
    } catch (error) {
      setFaults({ all: textOf(error) });
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field label={t('name')} error={faults.name} required>
        {(props) => (
          <Input
            {...props}
            value={name}
            maxLength={100}
            onChange={(event) => setName(event.target.value)}
          />
        )}
      </Field>
      <fieldset>
        <legend className="font-medium">{t('api-key-scopes')}</legend>
        {SCOPES.map((scope) => (
          <Checkbox
            key={scope}
            label={names[scope]}
            checked={scopes.includes(scope)}
            onChange={() =>
              setScopes(
                scopes.includes(scope)
                  ? scopes.filter((one) => one !== scope)
                  : [...scopes, scope]
              )
            }
          />
        ))}
        {faults.scopes && (
          <p role="alert" className="text-sm text-no">
            {faults.scopes}
          </p>
        )}
      </fieldset>
      {isOwner ? (
        <Field
          label={t('api-key-credits')}
          hint={t('api-key-credits-hint')}
          error={faults.credits}
        >
          {(props) => (
            <Input
              {...props}
              inputMode="numeric"
              value={credits}
              onChange={(event) => setCredits(event.target.value)}
            />
          )}
        </Field>
      ) : (
        <p className="text-mut">{t('api-key-owner')}</p>
      )}
      <Field label={t('api-key-ends')}>
        {(props) => (
          <Select
            {...props}
            value={days}
            onChange={(event) => setDays(event.target.value)}
          >
            {['30', '90', '365'].map((value) => (
              <option key={value} value={value}>
                {t('api-key-days', { number: value })}
              </option>
            ))}
            <option value="">{t('api-key-never')}</option>
          </Select>
        )}
      </Field>
      {faults.all && (
        <p role="alert" className="text-no">
          {faults.all}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('close')}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {t('create-api-key')}
        </Button>
      </div>
    </form>
  );
};

/** Asks for the rights of the key, and then shows the new key one time. */
export const NewAPIKey = ({
  teamId,
  isOwner,
  open,
  onClose,
  onCreated,
}: {
  teamId: string;
  isOwner: boolean;
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
}) => {
  const { t } = useTranslation('common');
  const [token, setToken] = useState('');
  const close = () => {
    onClose();
    setToken('');
  };
  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title={t('new-api-key')}
      description={token ? t('new-api-warning') : t('api-key-description')}
      footer={token && <Button onClick={close}>{t('close')}</Button>}
    >
      {token ? (
        <InputWithCopyButton label={t('api-key')} value={token} />
      ) : (
        <CreateForm
          teamId={teamId}
          isOwner={isOwner}
          onClose={close}
          onCreated={(next) => {
            setToken(next);
            onCreated();
          }}
        />
      )}
    </Dialog>
  );
};

const LimitForm = ({
  teamId,
  apiKey,
  onClose,
  onSaved,
}: {
  teamId: string;
  apiKey: ApiKey;
  onClose: () => void;
  onSaved: () => Promise<unknown>;
}) => {
  const { t } = useTranslation('common');
  const [text, setText] = useState(apiKey.daily_credits?.toString() ?? '');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const limit = creditsOf(text);
    if (limit === undefined) return setProblem(t('limit-error'));
    setBusy(true);
    try {
      await limitKey(teamId, apiKey.id, limit);
      await onSaved();
      onClose();
    } catch (error) {
      setProblem(textOf(error));
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field
        label={t('api-key-credits')}
        hint={t('api-key-credits-hint')}
        error={problem}
      >
        {(props) => (
          <Input
            {...props}
            inputMode="numeric"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        )}
      </Field>
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {t('limit-save')}
        </Button>
      </div>
    </form>
  );
};

export const LimitDialog = ({
  teamId,
  apiKey,
  onClose,
  onSaved,
}: {
  teamId: string;
  apiKey: ApiKey | null;
  onClose: () => void;
  onSaved: () => Promise<unknown>;
}) => {
  const { t } = useTranslation('common');
  return (
    <Dialog
      open={apiKey !== null}
      onOpenChange={onClose}
      title={apiKey ? t('limit-title', { name: apiKey.name }) : ''}
      closeLabel={t('close')}
    >
      {apiKey && (
        <LimitForm
          teamId={teamId}
          apiKey={apiKey}
          onClose={onClose}
          onSaved={onSaved}
        />
      )}
    </Dialog>
  );
};
