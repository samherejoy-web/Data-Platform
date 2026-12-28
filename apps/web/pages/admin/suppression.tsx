import { adminLayout } from '@/components/admin/AdminPage';
import { Suppression } from '@/components/admin/Suppression';
import { rolesOf } from '@/lib/admin/areas';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const SuppressionPage = ({ staff }: StaffPageProps) => (
  <Suppression staff={staff} />
);

SuppressionPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/suppression'));

export default SuppressionPage;
