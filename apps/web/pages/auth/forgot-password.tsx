import OtherPage from '@/components/auth/OtherPage';
import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { InputWithLabel } from '@/components/shared';
import GoogleReCAPTCHA from '@/components/shared/GoogleReCAPTCHA';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import env from '@/lib/env';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { type ReactElement, useRef, useState } from 'react';
import type ReCAPTCHA from 'react-google-recaptcha';
import type { NextPageWithLayout } from 'types';
import * as Yup from 'yup';

const ForgotPassword: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ recaptchaSiteKey }) => {
  const { t } = useTranslation('common');
  const recaptchaRef = useRef<ReCAPTCHA>(null);
  const [recaptchaToken, setRecaptchaToken] = useState('');

  const formik = useFormik({
    initialValues: { email: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string().required().email().max(maxLengthPolicies.email),
    }),
    onSubmit: async (values) => {
      try {
        await send('POST', '/api/auth/forgot-password', {
          ...values,
          recaptchaToken,
        });
        toast.success(t('password-reset-link-sent'));
      } catch (error) {
        toast.error((error as Error).message);
      } finally {
        formik.resetForm();
        recaptchaRef.current?.reset();
      }
    },
  });

  return (
    <>
      <Card>
        <form onSubmit={formik.handleSubmit} noValidate className="space-y-4">
          <InputWithLabel
            type="email"
            label={t('email')}
            name="email"
            autoComplete="email"
            placeholder={t('email')}
            value={formik.values.email}
            error={formik.touched.email ? formik.errors.email : undefined}
            onChange={formik.handleChange}
          />
          <GoogleReCAPTCHA
            recaptchaRef={recaptchaRef}
            onChange={setRecaptchaToken}
            siteKey={recaptchaSiteKey}
          />
          <SubmitButton busy={formik.isSubmitting}>
            {t('email-password-reset-link')}
          </SubmitButton>
        </form>
      </Card>
      <OtherPage
        question={t('already-have-an-account')}
        link={t('sign-in')}
        href="/auth/login"
      />
    </>
  );
};

ForgotPassword.getLayout = function getLayout(page: ReactElement) {
  return <AuthLayout heading="reset-password">{page}</AuthLayout>;
};

export const getServerSideProps = async (
  context: GetServerSidePropsContext
) => {
  const { locale }: GetServerSidePropsContext = context;

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      recaptchaSiteKey: env.recaptcha.siteKey,
    },
  };
};

export default ForgotPassword;
