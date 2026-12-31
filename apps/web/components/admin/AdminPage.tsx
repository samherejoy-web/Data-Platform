/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useCustomSignOut } from 'hooks/useCustomSignout';
import Link from 'next/link';
import type { ReactElement, ReactNode } from 'react';
import { Alert, PageTitle, SectionHeader } from '@/components/shared';
import { AdminShell } from '@/components/shell/AdminShell';
import { Button } from '@/components/ui/button';
import { PageState } from '@/components/ui/page-state';
import { areasOf } from '@/lib/admin/areas';
import type { StaffPageProps } from '@/lib/staff/guard';

const StaffActions = () => {
  const signOut = useCustomSignOut();
  return (
    <>
      {/* A phone has no space for this link. */}
      <Link href="/dashboard" className="ui-link max-sm:hidden">
        Customer pages
      </Link>
      <Button onClick={signOut}>Sign out</Button>
    </>
  );
};

/** The getLayout of each staff page. The navigation has only the pages that this role can open. */
export const adminLayout = (page: ReactElement<StaffPageProps>) => {
  const { role, secondFactor } = page.props.staff;
  const nav = areasOf(role).filter(
    // Without the second factor, each other page comes back to this one.
    ({ href }) => secondFactor === 'active' || href === '/admin/security'
  );
  return (
    <AdminShell nav={nav} homeHref="/admin" actions={<StaffActions />}>
      {page}
    </AdminShell>
  );
};

export const AdminPage = ({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
}) => (
  <div className="space-y-[18px]">
    <PageTitle title={title} />
    <SectionHeader
      level="h1"
      title={title}
      description={description}
      action={action}
    />
    {children}
  </div>
);

/** In place of content that did not load. */
export const LoadError = ({
  error,
  onRetry,
}: {
  error: Error;
  onRetry: () => unknown;
}) => (
  <PageState
    kind="error"
    description={error.message}
    action={<Button onClick={() => void onRetry()}>Try again</Button>}
  />
);

/** Someone else saved first. The typed text stays until the person reloads. */
export const Conflict = ({
  thing,
  onReload,
}: {
  thing: string;
  onReload: () => unknown;
}) => (
  <Alert status="error">
    <p>{`Someone changed ${thing}. Reload to see the new version.`}</p>
    <p className="mt-1 text-mut">A reload replaces what you typed.</p>
    <Button className="mt-2.5" onClick={() => void onReload()}>
      Reload
    </Button>
  </Alert>
);
