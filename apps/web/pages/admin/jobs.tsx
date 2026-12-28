import { adminLayout } from '@/components/admin/AdminPage';
import { Jobs } from '@/components/admin/Jobs';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const JobsPage = () => <Jobs />;

JobsPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/jobs'));

export default JobsPage;
