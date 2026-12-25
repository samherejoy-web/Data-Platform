import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';

import { UpdatePassword } from '@/components/account';
import { PageTitle, SectionHeader } from '@/components/shared';
import ManageSessions from '@/components/account/ManageSessions';

const Security = () => {
  const { t } = useTranslation('common');
  return (
    <div className="space-y-6">
      <PageTitle title={t('security')} />
      <SectionHeader level="h1" title={t('security')} />
      <UpdatePassword />
      <ManageSessions />
    </div>
  );
};

export const getServerSideProps = async ({
  locale,
}: GetServerSidePropsContext) => {
  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
    },
  };
};

export default Security;
