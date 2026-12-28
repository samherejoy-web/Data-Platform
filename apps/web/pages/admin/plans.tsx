import { adminLayout } from '@/components/admin/AdminPage';
import { Plans } from '@/components/admin/Plans';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const PlansPage = () => <Plans />;

PlansPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/plans'));

export default PlansPage;
