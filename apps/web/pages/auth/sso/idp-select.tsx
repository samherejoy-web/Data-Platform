import { AuthLayout } from '@/components/layouts';
import { LetterAvatar } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import env from '@/lib/env';
import jackson from '@/lib/jackson';
import { SAMLSSORecord } from '@boxyhq/saml-jackson';
import type { GetServerSidePropsContext } from 'next';
import { useRouter } from 'next/router';
import type { ReactElement } from 'react';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';

interface IdPSelectionProps {
  connections: SAMLSSORecord[];
}

export default function IdPSelection({ connections }: IdPSelectionProps) {
  const router = useRouter();

  const connectionSelected = (clientID: string) => {
    return router.push(`${router.asPath}&idp_hint=${clientID}`);
  };

  return (
    <Card>
      <ul className="space-y-2.5">
        {connections.map(({ clientID, name }) => (
          <li key={clientID}>
            <Button
              className="w-full !justify-start"
              onClick={() => connectionSelected(clientID)}
            >
              {name && <LetterAvatar name={name} />}
              {name}
            </Button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

IdPSelection.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="sso-login" description="desc-sso-login">
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async ({
  query,
  locale,
}: GetServerSidePropsContext) => {
  if (!env.teamFeatures.sso) {
    return { notFound: true };
  }

  const { apiController } = await jackson();

  const paramsToRelay = { ...query } as { [key: string]: string };

  const { authFlow, tenant, product, idp_hint } = query as {
    authFlow: 'sp-initiated';
    tenant?: string;
    product?: string;
    idp_hint?: string;
    entityId?: string;
  };

  if (!tenant || !product) {
    return {
      redirect: {
        destination: '/auth/sso',
        permanent: false,
      },
    };
  }

  // The user has selected an IdP to continue with
  if (idp_hint) {
    const params = new URLSearchParams(paramsToRelay).toString();

    const destinations = {
      'sp-initiated': `/api/oauth/authorize?${params}`,
    };

    return {
      redirect: {
        destination: destinations[authFlow],
        permanent: false,
      },
    };
  }

  // No IdP selected, fetch the list of IdPs
  const connections = await apiController.getConnections({
    tenant,
    product,
  });

  // Transform the connections into a format that we can use
  // Send only the clientID and name to the frontend
  const connectionsFormatted = connections.map((connection) => {
    const idpMetadata =
      'idpMetadata' in connection ? connection.idpMetadata : undefined;
    const oidcProvider =
      'oidcProvider' in connection ? connection.oidcProvider : undefined;

    const name =
      connection.name ||
      (idpMetadata
        ? idpMetadata.friendlyProviderName || idpMetadata.provider
        : oidcProvider?.friendlyProviderName || oidcProvider?.provider);

    return {
      clientID: connection.clientID,
      name,
    };
  });

  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      connections: connectionsFormatted,
    },
  };
};
