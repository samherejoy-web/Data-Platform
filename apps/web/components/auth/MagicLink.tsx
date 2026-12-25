import { InputWithLabel, Loading, PageTitle } from '@/components/shared';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import env from '@/lib/env';
import { useFormik } from 'formik';
import useInvitation from 'hooks/useInvitation';
import useSignedInRedirect from 'hooks/useSignedInRedirect';
import { signIn } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import * as Yup from 'yup';
import OtherPage from './OtherPage';
import Separator from './Separator';
import SubmitButton from './SubmitButton';

const MagicLink = ({ csrfToken }: { csrfToken: string | undefined }) => {
  const { t } = useTranslation('common');
  const { invitation } = useInvitation();
  const loading = useSignedInRedirect();

  const params = invitation ? `?token=${invitation.token}` : '';
  const callbackUrl = invitation
    ? `/invitations/${invitation.token}`
    : env.redirectIfAuthenticated;

  const formik = useFormik({
    initialValues: { email: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string().required().email().max(maxLengthPolicies.email),
    }),
    onSubmit: async (values) => {
      const response = await signIn('email', {
        email: values.email,
        csrfToken,
        redirect: false,
        callbackUrl,
      });
      formik.resetForm();
      if (response?.error) {
        toast.error(t('email-login-error'));
      } else if (response?.ok) {
        toast.success(t('email-login-success'));
      }
    },
  });

  if (loading) return <Loading />;

  return (
    <>
      <PageTitle title={t('magic-link-title')} />
      <Card>
        <form onSubmit={formik.handleSubmit} noValidate className="space-y-4">
          <InputWithLabel
            type="email"
            label={t('email')}
            name="email"
            autoComplete="email"
            placeholder={t('email-placeholder')}
            value={formik.values.email}
            hint={t('magic-link-hint')}
            error={formik.touched.email ? formik.errors.email : undefined}
            onChange={formik.handleChange}
          />
          <SubmitButton busy={formik.isSubmitting}>
            {t('send-magic-link')}
          </SubmitButton>
        </form>
        <Separator />
        <div className="space-y-2.5">
          <Link
            href={`/auth/login${params}`}
            className={buttonClass('secondary', 'w-full')}
          >
            {t('sign-in-with-password')}
          </Link>
          <Link
            href="/auth/sso"
            className={buttonClass('secondary', 'w-full')}
          >
            {t('continue-with-saml-sso')}
          </Link>
        </div>
      </Card>
      <OtherPage
        question={t('dont-have-an-account')}
        link={t('create-a-free-account')}
        href={`/auth/join${params}`}
      />
    </>
  );
};

export default MagicLink;
