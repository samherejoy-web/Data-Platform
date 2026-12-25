import { AuthLayout } from '@/components/layouts';
import { Button, buttonClass } from '@/components/ui/button';
import type { GetStaticPropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import Link from 'next/link';
import { useRouter } from 'next/router';
import type { ReactElement } from 'react';

const Custom404 = () => {
  const { t } = useTranslation('common');
  const router = useRouter();
  return (
    <div className="flex flex-wrap gap-2.5">
      <Link href="/" className={buttonClass('primary')}>
        {t('go-home')}
      </Link>
      <Button onClick={() => router.back()}>{t('go-back')}</Button>
    </div>
  );
};

export default Custom404;

Custom404.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="page-not-found" description="sorry-not-found">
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
