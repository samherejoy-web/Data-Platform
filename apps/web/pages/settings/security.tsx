import type { GetServerSidePropsContext } from 'next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';

import { UpdatePassword } from '@/components/account';
import ManageSessions from '@/components/account/ManageSessions';

const Security = () => {
  return (
    <div className="flex gap-10 flex-col">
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
