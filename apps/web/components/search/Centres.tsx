import { useTranslation } from 'next-i18next';
import { useMemo, useState } from 'react';
import { PageTitle } from '@/components/shared';
import { Switch } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { CENTRE, type Node, type Rule } from '@/lib/search/state';
import { Search } from './Search';

const SIZES = [50, 100, 500, 1000, 5000];

const rule = (field: string, op: Rule['op'], values: string[]): Rule => ({
  field,
  op,
  values,
  exclude: false,
  match: 'any',
});

/** The global centres: companies in India with a parent in a different country. */
export const Centres = ({ teamId }: { teamId: string }) => {
  const { t, i18n } = useTranslation('common');
  const [service, setService] = useState(false);
  const [size, setSize] = useState(0);
  const base = useMemo<Node[]>(
    () => [
      rule(
        CENTRE,
        'is',
        service ? ['in_house', 'service_company'] : ['in_house']
      ),
      ...(size ? [rule('employee_count', 'between', [`${size}`, ''])] : []),
    ],
    [service, size]
  );
  return (
    <>
      <PageTitle title={t('centres')} />
      <Search
        // A new base is a new search, from its first page.
        key={JSON.stringify(base)}
        teamId={teamId}
        title={t('centres')}
        start="company"
        base={base}
        intro={
          <div className="grid gap-3">
            <p className="max-w-[75ch] text-mut">{t('centres-definition')}</p>
            <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
              <Field label={t('centres-size')}>
                {(props) => (
                  <Select
                    {...props}
                    className="!w-auto"
                    value={size}
                    onChange={(event) => setSize(Number(event.target.value))}
                  >
                    <option value={0}>{t('centres-any-size')}</option>
                    {SIZES.map((value) => (
                      <option key={value} value={value}>
                        {t('centres-min-size', {
                          number: value.toLocaleString(i18n.language),
                        })}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Switch
                label={t('centres-show-service')}
                checked={service}
                onChange={(event) => setService(event.target.checked)}
              />
            </div>
          </div>
        }
      />
    </>
  );
};
