import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import useTeam from 'hooks/useTeam';
import type { ReactElement } from 'react';
import { Exports } from '@/components/exports/Exports';
import { AccountLayout } from '@/components/layouts';
import { Error, Loading } from '@/components/shared';

const ExportsPage = () => {
  const { t } = useTranslation('common');
  const { isLoading, isError, team } = useTeam();
  if (isLoading) return <Loading />;
  if (isError) return <Error message={isError.message} />;
  if (!team) return <Error message={t('team-not-found')} />;
  return <Exports key={team.id} teamId={team.id} slug={team.slug} />;
};

ExportsPage.getLayout = (page: ReactElement) => (
  <AccountLayout wide>{page}</AccountLayout>
);

export const getServerSideProps = async ({
  locale,
}: GetServerSidePropsContext) => ({
  props: locale ? await serverSideTranslations(locale, ['common']) : {},
});

export default ExportsPage;
