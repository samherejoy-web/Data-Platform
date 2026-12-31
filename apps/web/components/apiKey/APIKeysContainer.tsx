import { Error, Loading } from '@/components/shared';
import { TeamTab } from '@/components/team';
import useTeam from 'hooks/useTeam';
import { useTranslation } from 'next-i18next';
import APIKeys from './APIKeys';
import { TeamFeature } from 'types';

const APIKeysContainer = ({
  teamFeatures,
  mcpAddress,
}: {
  teamFeatures: TeamFeature;
  mcpAddress: string;
}) => {
  const { t } = useTranslation('common');

  const { isLoading, isError, team } = useTeam();

  if (isLoading) {
    return <Loading />;
  }

  if (isError) {
    return <Error message={isError.message} />;
  }

  if (!team) {
    return <Error message={t('team-not-found')} />;
  }

  return (
    <>
      <TeamTab activeTab="api-keys" team={team} teamFeatures={teamFeatures} />
      <APIKeys team={team} mcpAddress={mcpAddress} />
    </>
  );
};

export default APIKeysContainer;
