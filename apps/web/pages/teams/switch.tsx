import { AuthLayout } from '@/components/layouts';
import { getSession } from '@/lib/session';
import { deleteCookie } from 'cookies-next';
import { getTeams } from 'models/team';
import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { useSession } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import { type ReactElement, useEffect } from 'react';
import { toast } from '@/components/ui/toast';
import type { NextPageWithLayout } from 'types';

const Organizations: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ teams }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { status } = useSession();

  useEffect(() => {
    if (status === 'unauthenticated') router.push('/auth/login');
  }, [status, router]);

  useEffect(() => {
    if (teams === null) {
      toast.error(t('no-active-team'));
      return;
    }

    router.push(`/dashboard`);
  });

  return (
    <h1 className="text-2xl font-semibold leading-tight">{t('choose-team')}</h1>
  );
};

Organizations.getLayout = function getLayout(page: ReactElement) {
  return <AuthLayout>{page}</AuthLayout>;
};

export const getServerSideProps = async (
  context: GetServerSidePropsContext
) => {
  const { req, res, locale }: GetServerSidePropsContext = context;

  const session = await getSession(req, res);

  deleteCookie('pending-invite', { req, res });

  const teams = await getTeams(session?.user.id as string);

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      teams: JSON.parse(JSON.stringify(teams)),
    },
  };
};

export default Organizations;
