import { adminLayout } from '@/components/admin/AdminPage';
import { Audit } from '@/components/admin/Audit';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const AuditPage = () => <Audit />;

AuditPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/audit'));

export default AuditPage;
