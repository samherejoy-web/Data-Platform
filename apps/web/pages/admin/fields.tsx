import { adminLayout } from '@/components/admin/AdminPage';
import { Fields } from '@/components/admin/Fields';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const FieldsPage = () => <Fields />;

FieldsPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/fields'));

export default FieldsPage;
