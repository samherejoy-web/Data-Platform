import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import type { ReactElement } from 'react';
import type { NextPageWithLayout } from 'types';
import { Connect } from '@/components/apiKey/Connect';
import { AuthLayout } from '@/components/layouts';
import type { ConnectRequest } from '@/lib/connect';
import { CoreError, coreFetch } from '@/lib/core/client';
import env from '@/lib/env';
import { prisma } from '@/lib/prisma';
import { readSession } from '@/lib/session';

const ConnectPage: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ id, request, teams, ended }) => {
  const { t } = useTranslation('common');
  return request ? (
    <Connect id={id} request={request} teams={teams} />
  ) : (
    <p role="alert">{ended ? t('connect-ended') : t('connect-failed')}</p>
  );
};

ConnectPage.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="connect-title" description="connect-text">
      {page}
    </AuthLayout>
  );
};

// The core service gives 404 without its OAuth server, and 410 for an old request.
const read = async (req: GetServerSidePropsContext['req'], id: string) => {
  try {
    const request = await coreFetch<ConnectRequest>(
      { headers: { cookie: req.headers.cookie }, cookies: req.cookies },
      `/v1/connections/requests/${encodeURIComponent(id)}`
    );
    return { request, ended: false };
  } catch (error) {
    if (!(error instanceof CoreError)) throw error;
    return { request: null, ended: [404, 410].includes(error.status) };
  }
};

export const getServerSideProps = async ({
  req,
  query,
  locale,
}: GetServerSidePropsContext) => {
  // The middleware sends a person without a session to the sign-in.
  const session = await readSession(req);
  if (!env.teamFeatures.apiKey || !session) return { notFound: true as const };
  const id = typeof query.request === 'string' ? query.request : '';
  const members = await prisma.teamMember.findMany({
    where: { userId: session.user.id, role: { in: ['OWNER', 'ADMIN'] } },
    select: { role: true, team: { select: { id: true, name: true } } },
    orderBy: { team: { name: 'asc' } },
  });
  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      id,
      teams: members.map(({ role, team }) => ({
        ...team,
        isOwner: role === 'OWNER',
      })),
      ...(await read(req, id)),
    },
  };
};

export default ConnectPage;
