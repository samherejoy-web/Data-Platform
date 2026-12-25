import { Join, JoinWithInvitation } from '@/components/auth';
import OtherPage from '@/components/auth/OtherPage';
import ProviderButtons from '@/components/auth/ProviderButtons';
import Separator from '@/components/auth/Separator';
import { AuthLayout } from '@/components/layouts';
import { Loading, PageTitle } from '@/components/shared';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { authProviderEnabled } from '@/lib/auth';
import env from '@/lib/env';
import useSignedInRedirect from 'hooks/useSignedInRedirect';
import { GetServerSidePropsContext, InferGetServerSidePropsType } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import { type ReactElement, useEffect } from 'react';
import type { NextPageWithLayout } from 'types';

const Signup: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ authProviders, recaptchaSiteKey }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const loading = useSignedInRedirect();
  const { error, token } = router.query as { error: string; token: string };

  useEffect(() => {
    if (error) toast.error(t(error));
  }, [error, t]);

  if (loading) return <Loading />;

  const hasProvider = authProviders.github || authProviders.google;

  return (
    <>
      <PageTitle title={t('sign-up-title')} />
      <Card>
        {hasProvider && (
          <ProviderButtons
            github={authProviders.github}
            google={authProviders.google}
          />
        )}
        {hasProvider && authProviders.credentials && (
          <Separator text={t('or')} />
        )}
        {authProviders.credentials &&
          (token ? (
            <JoinWithInvitation
              inviteToken={token}
              recaptchaSiteKey={recaptchaSiteKey}
            />
          ) : (
            <Join recaptchaSiteKey={recaptchaSiteKey} />
          ))}
      </Card>
      <OtherPage
        question={t('already-have-an-account')}
        link={t('sign-in')}
        href={`/auth/login${token ? `?token=${token}` : ''}`}
      />
    </>
  );
};

Signup.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="get-started" description="create-a-new-account">
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async (
  context: GetServerSidePropsContext
) => {
  const { locale } = context;

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      authProviders: authProviderEnabled(),
      recaptchaSiteKey: env.recaptcha.siteKey,
    },
  };
};

export default Signup;
