import { useTranslation } from 'next-i18next';
import useSWR, { mutate } from 'swr';
import { creditsPath, readCredits } from '@/lib/money/api';

export const useCredits = (team: string) =>
  useSWR(creditsPath(team), () => readCredits(team));

export const reloadCredits = (team: string) => mutate(creditsPath(team));

/** The credits that this person can use now. */
export const Balance = ({ teamId }: { teamId: string }) => {
  const { t, i18n } = useTranslation('common');
  const { data } = useCredits(teamId);
  return (
    <p role="status" className="whitespace-nowrap tabular-nums text-mut">
      {data &&
        t('credits-available', {
          count: data.available,
          number: data.available.toLocaleString(i18n.language),
        })}
    </p>
  );
};
