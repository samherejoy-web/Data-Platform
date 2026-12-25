import { adminLayout } from '@/components/admin/AdminPage';
import { Overview } from '@/components/admin/Overview';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const OverviewPage = ({ staff }: StaffPageProps) => (
  <Overview role={staff.role} />
);

OverviewPage.getLayout = adminLayout;

export const getServerSideProps = staffPage();

export default OverviewPage;
