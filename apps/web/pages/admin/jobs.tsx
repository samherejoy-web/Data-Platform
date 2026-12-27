import { adminLayout } from '@/components/admin/AdminPage';
import { Jobs } from '@/components/admin/Jobs';
import { rolesOf } from '@/lib/admin/areas';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const JobsPage = ({ staff }: StaffPageProps) => <Jobs staff={staff} />;

JobsPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/jobs'));

export default JobsPage;
