import { useSession } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { type ReactNode, useEffect } from 'react';
import { SWRConfig } from 'swr';
import { Loading } from '../shared';
import { AppShell } from '../shell/AppShell';
import TeamMenu from './TeamMenu';
import UserMenu from './UserMenu';

/** The frame of the pages for a person with a session. */
export default function AccountLayout({
  wide = false,
  children,
}: {
  /** For a large table. The content uses the full width. */
  wide?: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation('common');
  const router = useRouter();
  const { status, data } = useSession();
  const { slug } = router.query;

  useEffect(() => {
    if (status === 'unauthenticated') router.push('/auth/login');
  }, [status, router]);

  return (
    <SWRConfig value={{ revalidateOnFocus: false }}>
      <AppShell
        homeHref="/dashboard"
        nav={[
          // The search belongs to a team, so it is here on the pages of a team.
          ...(typeof slug === 'string'
            ? [
                { label: t('search'), href: `/teams/${slug}/search` },
                { label: t('centres'), href: `/teams/${slug}/centres` },
                { label: t('list-audit'), href: `/teams/${slug}/list-audit` },
                { label: t('exports'), href: `/teams/${slug}/exports` },
                {
                  label: t('credits-and-billing'),
                  href: `/teams/${slug}/billing`,
                },
              ]
            : []),
          { label: t('all-teams'), href: '/teams' },
          { label: t('account'), href: '/settings/account' },
          { label: t('security'), href: '/settings/security' },
        ]}
        actions={
          data && (
            <>
              <TeamMenu />
              <UserMenu name={data.user.name ?? ''} />
            </>
          )
        }
      >
        <div className={wide ? undefined : 'max-w-5xl'}>
          {status === 'authenticated' ? children : <Loading />}
        </div>
      </AppShell>
    </SWRConfig>
  );
}
