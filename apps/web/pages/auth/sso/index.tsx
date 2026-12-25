import Separator from '@/components/auth/Separator';
import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { InputWithLabel, Loading } from '@/components/shared';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import env from '@/lib/env';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import useSignedInRedirect from 'hooks/useSignedInRedirect';
import { GetServerSidePropsContext, InferGetServerSidePropsType } from 'next';
import { signIn } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import Link from 'next/link';
import type { ReactElement } from 'react';
import type { NextPageWithLayout } from 'types';
import * as Yup from 'yup';

const SSO: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ jacksonProductId }) => {
  const { t } = useTranslation('common');
  const loading = useSignedInRedirect();

  const formik = useFormik({
    initialValues: { email: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string()
        .email()
        .required(t('require-email'))
        .max(maxLengthPolicies.email),
    }),
    onSubmit: async (values) => {
      try {
        const { teamId } = await send<{ teamId: string }>(
          'POST',
          '/api/auth/sso/verify',
          values
        );
        await signIn('boxyhq-saml', undefined, {
          tenant: teamId,
          product: jacksonProductId,
        });
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  if (loading) return <Loading />;

  return (
    <Card>
      <form onSubmit={formik.handleSubmit} noValidate className="space-y-4">
        <InputWithLabel
          type="email"
          label={t('email')}
          name="email"
          autoComplete="email"
          placeholder="user@company.example"
          value={formik.values.email}
          error={formik.touched.email ? formik.errors.email : undefined}
          onChange={formik.handleChange}
        />
        <SubmitButton busy={formik.isSubmitting}>
          {t('continue-with-saml-sso')}
        </SubmitButton>
      </form>
      <Separator />
      <div className="space-y-2.5">
        <Link href="/auth/login" className={buttonClass('secondary', 'w-full')}>
          {t('sign-in-with-password')}
        </Link>
        <Link
          href="/auth/magic-link"
          className={buttonClass('secondary', 'w-full')}
        >
          {t('sign-in-with-email')}
        </Link>
      </div>
    </Card>
  );
};

SSO.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout
      heading="signin-with-saml-sso"
      description="desc-signin-with-saml-sso"
    >
      {page}
    </AuthLayout>
  );
};

export async function getServerSideProps({
  locale,
}: GetServerSidePropsContext) {
  if (!env.teamFeatures.sso) {
    return { notFound: true };
  }

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      jacksonProductId: env.jackson.productId,
    },
  };
}

export default SSO;
