import type { StaffRole } from '@prisma/client';
import type { GetServerSidePropsContext } from 'next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { prisma } from '@/lib/prisma';
import { type StaffPageProps, staffPage } from './guard';

export type CustomerPageProps = StaffPageProps & {
  team: { id: string; name: string; slug: string };
};

/** The getServerSideProps of a page for one customer. A wrong role or a wrong ID gets 404. */
export const customerPage =
  (...roles: StaffRole[]) =>
  async (context: GetServerSidePropsContext) => {
    const result = await staffPage(...roles)(context);
    if (!('props' in result)) return result;
    const team = await prisma.team.findUnique({
      where: { id: String(context.params?.id) },
      select: { id: true, name: true, slug: true },
    });
    if (!team) return { notFound: true as const };
    // The pages of the customer have translated texts.
    const texts = await serverSideTranslations(context.locale ?? 'en', [
      'common',
    ]);
    return { props: { ...(await result.props), team, ...texts } };
  };
