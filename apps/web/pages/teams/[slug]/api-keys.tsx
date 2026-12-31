import APIKeysContainer from '@/components/apiKey/APIKeysContainer';
import { GetServerSidePropsContext } from 'next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import env from '@/lib/env';

const APIKeys = ({ teamFeatures, mcpAddress }) => {
  return (
    <APIKeysContainer teamFeatures={teamFeatures} mcpAddress={mcpAddress} />
  );
};

export async function getServerSideProps({
  locale,
}: GetServerSidePropsContext) {
  if (!env.teamFeatures.apiKey) {
    return {
      notFound: true,
    };
  }

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      teamFeatures: env.teamFeatures,
      mcpAddress: new URL('/mcp', env.appUrl).href,
    },
  };
}

export default APIKeys;
