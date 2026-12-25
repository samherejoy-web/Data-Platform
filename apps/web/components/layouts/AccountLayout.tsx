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
export default function AccountLayout({ children }: { children: ReactNode }) {
  const { t } = useTranslation('common');
  const router = useRouter();
  const { status, data } = useSession();

  useEffect(() => {
    if (status === 'unauthenticated') router.push('/auth/login');
  }, [status, router]);

  return (
    <SWRConfig value={{ revalidateOnFocus: false }}>
      <AppShell
        homeHref="/dashboard"
        nav={[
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
        <div className="max-w-5xl">
          {status === 'authenticated' ? children : <Loading />}
        </div>
      </AppShell>
    </SWRConfig>
  );
}
