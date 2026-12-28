import { adminLayout } from '@/components/admin/AdminPage';
import { Markets } from '@/components/admin/Markets';
import { rolesOf } from '@/lib/admin/areas';
import { type StaffPageProps, staffPage } from '@/lib/staff/guard';

const MarketsPage = ({ staff }: StaffPageProps) => <Markets staff={staff} />;

MarketsPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/gates'));

export default MarketsPage;
