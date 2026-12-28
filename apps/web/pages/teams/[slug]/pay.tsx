import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import { Pay } from '@/components/billing/Pay';
import env from '@/lib/env';

const PayPage = () => {
  const { t } = useTranslation('common');
  const { query } = useRouter();
  return <Pay title={t('pay-title')} back={`/teams/${query.slug}/billing`} />;
};

export const getServerSideProps = async ({
  locale,
}: GetServerSidePropsContext) =>
  env.teamFeatures.payments
    ? { props: locale ? await serverSideTranslations(locale, ['common']) : {} }
    : { notFound: true };

export default PayPage;
