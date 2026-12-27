import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import useTeam from 'hooks/useTeam';
import { Billing } from '@/components/billing/Billing';
import { Error, Loading } from '@/components/shared';
import env from '@/lib/env';

const BillingPage = () => {
  const { t } = useTranslation('common');
  const { isLoading, isError, team } = useTeam();
  if (isLoading) return <Loading />;
  if (isError) return <Error message={isError.message} />;
  if (!team) return <Error message={t('team-not-found')} />;
  return <Billing key={team.id} team={team} />;
};

export const getServerSideProps = async ({
  locale,
}: GetServerSidePropsContext) =>
  env.teamFeatures.payments
    ? { props: locale ? await serverSideTranslations(locale, ['common']) : {} }
    : { notFound: true };

export default BillingPage;
