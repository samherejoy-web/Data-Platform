import { adminLayout } from '@/components/admin/AdminPage';
import { Customer } from '@/components/admin/Customer';
import { rolesOf } from '@/lib/admin/areas';
import {
  type CustomerPageProps,
  customerPage,
} from '@/lib/staff/customer-page';

const CustomerPage = ({ staff, team }: CustomerPageProps) => (
  <Customer key={team.id} staff={staff} team={team} />
);

CustomerPage.getLayout = adminLayout;

export const getServerSideProps = customerPage(...rolesOf('/admin/customers'));

export default CustomerPage;
