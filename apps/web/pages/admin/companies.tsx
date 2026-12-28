import { adminLayout } from '@/components/admin/AdminPage';
import { Companies } from '@/components/admin/Companies';
import { rolesOf } from '@/lib/admin/areas';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const CompaniesPage = ({ staff }: StaffPageProps) => (
  <Companies staff={staff} />
);

CompaniesPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/companies'));

export default CompaniesPage;
