import { adminLayout } from '@/components/admin/AdminPage';
import { Imports } from '@/components/admin/imports/Imports';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const ImportsPage = () => <Imports />;

ImportsPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/imports'));

export default ImportsPage;
