import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import useTeam from 'hooks/useTeam';
import type { ReactElement } from 'react';
import { AccountLayout } from '@/components/layouts';
import { Search } from '@/components/search/Search';
import { Error, Loading } from '@/components/shared';

const SearchPage = () => {
  const { t } = useTranslation('common');
  const { isLoading, isError, team } = useTeam();
  if (isLoading) return <Loading />;
  if (isError) return <Error message={isError.message} />;
  if (!team) return <Error message={t('team-not-found')} />;
  // Another team starts with a new search.
  return <Search key={team.id} teamId={team.id} />;
};

SearchPage.getLayout = (page: ReactElement) => (
  <AccountLayout wide>{page}</AccountLayout>
);

export const getServerSideProps = async ({
  locale,
}: GetServerSidePropsContext) => ({
  props: locale ? await serverSideTranslations(locale, ['common']) : {},
});

export default SearchPage;
