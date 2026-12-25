import { adminLayout } from '@/components/admin/AdminPage';
import { PageTitle } from '@/components/shared';
import { SecondFactor } from '@/components/staff/SecondFactor';
import { type StaffPageProps, securityPage } from '@/lib/staff/guard';

const Security = ({ staff }: StaffPageProps) => (
  <>
    <PageTitle title="Security" />
    <SecondFactor staff={staff} />
  </>
);

Security.getLayout = adminLayout;

export const getServerSideProps = securityPage;

export default Security;
