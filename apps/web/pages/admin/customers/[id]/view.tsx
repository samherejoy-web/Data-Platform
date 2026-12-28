import { adminLayout } from '@/components/admin/AdminPage';
import { CustomerView } from '@/components/admin/CustomerView';
import {
  type CustomerPageProps,
  customerPage,
} from '@/lib/staff/customer-page';

const ViewPage = ({ team }: CustomerPageProps) => (
  <CustomerView key={team.id} team={team} />
);

ViewPage.getLayout = adminLayout;

// The core service starts a view only for these roles.
export const getServerSideProps = customerPage('superadmin', 'support');

export default ViewPage;
