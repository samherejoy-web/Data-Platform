import AgreeMessage from '@/components/auth/AgreeMessage';
import OtherPage from '@/components/auth/OtherPage';
import ProviderButtons from '@/components/auth/ProviderButtons';
import Separator from '@/components/auth/Separator';
import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import {
  Alert,
  Form,
  InputWithLabel,
  Loading,
  PageTitle,
  PasswordField,
} from '@/components/shared';
import GoogleReCAPTCHA from '@/components/shared/GoogleReCAPTCHA';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { authProviderEnabled } from '@/lib/auth';
import { maxLengthPolicies } from '@/lib/common';
import env from '@/lib/env';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import { ownPath } from '@/lib/own-path';
import useSignedInRedirect from 'hooks/useSignedInRedirect';
import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import Link from 'next/link';
import { useRouter } from 'next/router';
import { type ReactElement, useEffect, useRef, useState } from 'react';
import type ReCAPTCHA from 'react-google-recaptcha';
import type { NextPageWithLayout } from 'types';
import * as Yup from 'yup';

type Message = { text: string; status: 'error' | 'success' };

const Login: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ authProviders, recaptchaSiteKey }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const [recaptchaToken, setRecaptchaToken] = useState('');
  const [message, setMessage] = useState<Message | null>(null);
  const recaptchaRef = useRef<ReCAPTCHA>(null);

  const { error, success, token } = router.query as {
    error: string;
    success: string;
    token: string;
  };

  useEffect(() => {
    if (error) setMessage({ text: error, status: 'error' });
    if (success) setMessage({ text: success, status: 'success' });
  }, [error, success]);

  const redirectUrl = token
    ? `/invitations/${token}`
    : (ownPath(router.query.callbackUrl) ?? env.redirectIfAuthenticated);
  const loading = useSignedInRedirect(redirectUrl);

  const formik = useFormik({
    initialValues: { email: '', password: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string().required().email().max(maxLengthPolicies.email),
      password: Yup.string().required().max(maxLengthPolicies.password),
    }),
    onSubmit: async ({ email, password }) => {
      try {
        await send('POST', '/api/auth/login', {
          email,
          password,
          recaptchaToken,
        });
        // A full page load reads the new session.
        window.location.assign(redirectUrl);
      } catch (error) {
        formik.resetForm();
        recaptchaRef.current?.reset();
        setMessage({ text: (error as Error).message, status: 'error' });
      }
    },
  });

  if (loading) return <Loading />;

  const params = token ? `?token=${token}` : '';
  const hasProvider = authProviders.github || authProviders.google;

  return (
    <>
      <PageTitle title={t('login-title')} />
      {message && (
        <Alert status={message.status} className="mb-5">
          {t(message.text)}
        </Alert>
      )}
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

        {authProviders.credentials && (
          <Form
            formik={formik}
            onTry={() => setMessage(null)}
            className="space-y-4"
          >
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
            <div>
              <PasswordField
                label={t('password')}
                name="password"
                autoComplete="current-password"
                placeholder={t('password')}
                value={formik.values.password}
                error={
                  formik.touched.password ? formik.errors.password : undefined
                }
                onChange={formik.handleChange}
              />
              <p className="mt-2 text-sm">
                <Link href="/auth/forgot-password" className="ui-link">
                  {t('forgot-password')}
                </Link>
              </p>
            </div>
            <GoogleReCAPTCHA
              recaptchaRef={recaptchaRef}
              onChange={setRecaptchaToken}
              siteKey={recaptchaSiteKey}
            />
            <SubmitButton busy={formik.isSubmitting}>
              {t('sign-in')}
            </SubmitButton>
            <AgreeMessage text={t('sign-in')} />
          </Form>
        )}

        {(authProviders.email || authProviders.saml) && (
          <>
            <Separator />
            <div className="space-y-2.5">
              {authProviders.email && (
                <Link
                  href={`/auth/magic-link${params}`}
                  className={buttonClass('secondary', 'w-full')}
                >
                  {t('sign-in-with-email')}
                </Link>
              )}
              {authProviders.saml && (
                <Link
                  href="/auth/sso"
                  className={buttonClass('secondary', 'w-full')}
                >
                  {t('continue-with-saml-sso')}
                </Link>
              )}
            </div>
          </>
        )}
      </Card>
      <OtherPage
        question={t('dont-have-an-account')}
        link={t('create-a-free-account')}
        href={`/auth/join${params}`}
      />
    </>
  );
};

Login.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="welcome-back" description="log-in-to-account">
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

export default Login;
