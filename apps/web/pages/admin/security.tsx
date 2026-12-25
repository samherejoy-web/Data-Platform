import type { ReactElement } from 'react';
import { AdminShell } from '@/components/shell/AdminShell';
import { BrandProvider } from '@/components/shell/BrandProvider';
import { SecondFactor } from '@/components/staff/SecondFactor';
import { type StaffPageProps, securityPage } from '@/lib/staff/guard';

const nav = [{ label: 'Security', href: '/admin/security' }];

const Security = ({ staff }: StaffPageProps) => <SecondFactor staff={staff} />;

Security.getLayout = (page: ReactElement) => (
  <BrandProvider>
    <AdminShell nav={nav}>{page}</AdminShell>
  </BrandProvider>
);

export const getServerSideProps = securityPage;

export default Security;
