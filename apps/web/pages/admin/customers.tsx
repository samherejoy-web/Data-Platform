import { adminLayout } from '@/components/admin/AdminPage';
import { Customers } from '@/components/admin/Customers';
import { rolesOf } from '@/lib/admin/areas';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const CustomersPage = ({ staff }: StaffPageProps) => (
  <Customers staff={staff} />
);

CustomersPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/customers'));

export default CustomersPage;
