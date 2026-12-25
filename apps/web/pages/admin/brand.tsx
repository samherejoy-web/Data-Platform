import { adminLayout } from '@/components/admin/AdminPage';
import { BrandEditor } from '@/components/admin/BrandEditor';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const BrandPage = () => <BrandEditor />;

BrandPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/brand'));

export default BrandPage;
