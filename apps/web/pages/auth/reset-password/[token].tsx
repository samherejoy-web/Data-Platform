import { ResetPasswordForm } from '@/components/auth';
import { AuthLayout } from '@/components/layouts';
import { prisma } from '@/lib/prisma';
import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { ReactElement } from 'react';
import type { NextPageWithLayout } from 'types';

const ResetPasswordPage: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ name }) => {
  return <ResetPasswordForm name={name} />;
};

ResetPasswordPage.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="reset-password" description="enter-new-password">
      {page}
    </AuthLayout>
  );
};

// After two sign-ups, the account has no password, and its name can be from a stranger.
const nameToCheck = async (token: unknown) => {
  if (typeof token !== 'string') return null;
  const reset = await prisma.passwordReset.findUnique({ where: { token } });
  if (!reset || reset.expiresAt < new Date()) return null;
  const user = await prisma.user.findUnique({ where: { email: reset.email } });
  return user && user.password === null ? user.name : null;
};

export const getServerSideProps = async (
  context: GetServerSidePropsContext
) => {
  const { locale, params } = context;

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      name: await nameToCheck(params?.token),
    },
  };
};

export default ResetPasswordPage;
