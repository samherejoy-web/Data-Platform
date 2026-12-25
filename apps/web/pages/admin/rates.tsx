import { adminLayout } from '@/components/admin/AdminPage';
import { Rates } from '@/components/admin/Rates';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const RatesPage = () => <Rates />;

RatesPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/rates'));

export default RatesPage;
