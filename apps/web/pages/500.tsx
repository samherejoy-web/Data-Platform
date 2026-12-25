import { AuthLayout } from '@/components/layouts';
import { Button } from '@/components/ui/button';
import type { GetStaticPropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import type { ReactElement } from 'react';

const Custom500 = () => {
  const { t } = useTranslation('common');
  const router = useRouter();
  return <Button onClick={() => router.back()}>{t('go-back')}</Button>;
};

export default Custom500;

Custom500.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="internal-server-error" description="try-again-later">
      {page}
    </AuthLayout>
  );
};

export async function getStaticProps({ locale }: GetStaticPropsContext) {
  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
    },
  };
}
