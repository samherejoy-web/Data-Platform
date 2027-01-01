import { useTranslation } from 'next-i18next';
import { type FormEvent, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { textOf } from '@/lib/admin/request';
import type { Scope } from '@/lib/apiKeys';
import {
  type ConnectRequest,
  type ConnectTeam,
  allowRequest,
  refuseRequest,
} from '@/lib/connect';
import { creditsOf, useScopeNames } from './NewAPIKey';

/** Asks the person if an assistant can use a team. The answer goes to the assistant. */
export const Connect = ({
  id,
  request,
  teams,
}: {
  id: string;
  request: ConnectRequest;
  teams: ConnectTeam[];
}) => {
  const { t } = useTranslation('common');
  const names = useScopeNames();
  const [teamId, setTeamId] = useState(teams[0]?.id ?? '');
  const [scopes, setScopes] = useState<Scope[]>(request.scopes.slice(0, 1));
  const [credits, setCredits] = useState('');
  const [faults, setFaults] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<'allow' | 'refuse' | null>(null);
  const team = teams.find((one) => one.id === teamId);
  const canSpend = Boolean(team?.isOwner && scopes.includes('reveal'));

  const decide = async (
    kind: 'allow' | 'refuse',
    ask: () => Promise<{ url: string }>
  ) => {
    if (busy) return;
    setBusy(kind);
    try {
      // The buttons stay busy, because the browser now leaves this page.
      window.location.assign((await ask()).url);
    } catch (error) {
      setFaults({ all: textOf(error) });
      setBusy(null);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const limit = canSpend ? creditsOf(credits) : null;
    const found = {
      ...(!scopes.length && { scopes: t('api-key-need-scope') }),
      ...(limit === undefined && { credits: t('limit-error') }),
    };
    setFaults(found);
    if (Object.keys(found).length || limit === undefined) return;
    void decide('allow', () =>
      allowRequest(id, teamId, { scopes, daily_credits: limit })
    );
  };

  return (
    <Card>
      <form onSubmit={submit} noValidate className="grid gap-5">
        <dl className="grid gap-3">
          <div>
            <dt className="text-[13px] text-mut">{t('connect-name')}</dt>
            <dd className="break-words font-medium">{request.name}</dd>
          </div>
          <div>
            <dt className="text-[13px] text-mut">{t('connect-address')}</dt>
            <dd className="break-all font-medium">{request.address}</dd>
            {request.this_computer && (
              <dd className="text-[13px] text-mut">
                {t('connect-this-computer')}
              </dd>
            )}
          </div>
        </dl>
        <p>{t('connect-warning')}</p>
        {teams.length ? (
          <>
            <Field label={t('team')}>
              {(props) => (
                <Select
                  {...props}
                  value={teamId}
                  onChange={(event) => setTeamId(event.target.value)}
                >
                  {teams.map(({ id: one, name }) => (
                    <option key={one} value={one}>
                      {name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <fieldset>
              <legend className="font-medium">{t('connect-rights')}</legend>
              {request.scopes.map((scope) => (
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
            {canSpend && (
              <Field
                label={t('api-key-credits')}
                hint={t('connect-credits-hint')}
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
            )}
            {scopes.includes('reveal') && !team?.isOwner && (
              <p className="text-mut">{t('connect-owner')}</p>
            )}
          </>
        ) : (
          <p role="alert">{t('connect-no-team')}</p>
        )}
        {faults.all && (
          <p role="alert" className="text-no">
            {faults.all}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button
            busy={busy === 'refuse'}
            onClick={() => void decide('refuse', () => refuseRequest(id))}
          >
            {t('connect-refuse')}
          </Button>
          {teams.length > 0 && (
            <Button type="submit" variant="primary" busy={busy === 'allow'}>
              {t('connect-allow')}
            </Button>
          )}
        </div>
      </form>
    </Card>
  );
};
