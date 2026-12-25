import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { Alert, InputWithLabel } from '@/components/shared';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import { GetServerSidePropsContext, InferGetServerSidePropsType } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import type { ReactElement } from 'react';
import type { NextPageWithLayout } from 'types';
import * as Yup from 'yup';

const ResendEmailToken: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = () => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { error } = router.query as { error?: string };

  const formik = useFormik({
    initialValues: { email: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string().required().email(),
    }),
    onSubmit: async (values) => {
      try {
        await send('POST', '/api/auth/resend-email-token', values);
        formik.resetForm();
        toast.success(t('confirm-link-sent'));
        router.push('/auth/confirm-email');
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <>
      {error && (
        <Alert status="error" className="mb-5">
          {t(error)}
        </Alert>
      )}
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
          <SubmitButton busy={formik.isSubmitting}>
            {t('resend-link')}
          </SubmitButton>
        </form>
      </Card>
    </>
  );
};

ResendEmailToken.getLayout = function getLayout(page: ReactElement) {
  return <AuthLayout heading="confirm-your-email">{page}</AuthLayout>;
};

export const getServerSideProps = async (
  context: GetServerSidePropsContext
) => {
  const { locale }: GetServerSidePropsContext = context;

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
    },
  };
};

export default ResendEmailToken;
