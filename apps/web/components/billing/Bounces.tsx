import { useTranslation } from 'next-i18next';
import { type FormEvent, useEffect, useState } from 'react';
import useSWR from 'swr';
import { reloadCredits } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { textOf } from '@/lib/admin/request';
import {
  BOUNCE_FILES,
  MAX_BOUNCE_BYTES,
  readBounces,
  sendBounces,
} from '@/lib/money/api';

const POLL_MS = 1500;

/** Sends a file with bounces, and shows the result for each reason. */
export const Bounces = ({ teamId }: { teamId: string }) => {
  const { t, i18n } = useTranslation('common');
  const [report, setReport] = useState<string | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const { data, error } = useSWR(
    report ? ['bounces', teamId, report] : null,
    () => readBounces(teamId, report!),
    {
      refreshInterval: (now) =>
        !now || now.status === 'processing' ? POLL_MS : 0,
    }
  );
  const credits = data?.credits ?? 0;
  const show = (value: number) => value.toLocaleString(i18n.language);

  useEffect(() => {
    if (credits) void reloadCredits(teamId);
  }, [credits, teamId]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const file = new FormData(event.currentTarget).get('file') as File;
    const type = file.name.split('.').pop()?.toLowerCase() ?? '';
    if (!file.size || !BOUNCE_FILES.includes(type)) {
      setProblem(t('bounce-file-error'));
      return;
    }
    if (file.size > MAX_BOUNCE_BYTES) {
      setProblem(t('bounce-file-large'));
      return;
    }
    setBusy(true);
    setProblem('');
    try {
      setReport((await sendBounces(teamId, type, file)).id);
    } catch (failure) {
      setProblem(textOf(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title={t('bounces')} description={t('bounces-hint')}>
      <form onSubmit={submit} noValidate className="grid gap-3 sm:max-w-lg">
        <Field
          label={t('bounce-file')}
          hint={t('bounce-file-hint')}
          error={problem}
        >
          {(props) => (
            <Input
              {...props}
              type="file"
              name="file"
              accept={BOUNCE_FILES.map((type) => `.${type}`).join()}
              className="h-auto py-1.5"
            />
          )}
        </Field>
        <Button type="submit" busy={busy} className="justify-self-start">
          {t('bounce-send')}
        </Button>
      </form>
      <div role="status" className="mt-4 empty:mt-0">
        {report &&
          (error ? (
            <p className="text-no">{textOf(error)}</p>
          ) : !data || data.status === 'processing' ? (
            <p>{t('bounce-working')}</p>
          ) : data.status === 'failed' ? (
            <p className="text-no">{data.message}</p>
          ) : (
            <>
              <p className="font-semibold">
                {t('bounce-credits', { number: show(credits) })}
              </p>
              {[
                [t('bounce-accepted'), data.accepted] as const,
                [t('bounce-waiting'), data.waiting] as const,
                [t('bounce-refused'), data.refused] as const,
              ]
                .filter(([, { count }]) => count > 0)
                .map(([name, { count, reasons }]) => (
                  <div key={name} className="mt-3">
                    <p className="font-medium">{`${name}: ${show(count)}`}</p>
                    <ul className="text-mut">
                      {reasons.map((one) => (
                        <li key={one.reason}>
                          {`${show(one.count)} – ${one.message}`}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
            </>
          ))}
      </div>
    </Card>
  );
};
