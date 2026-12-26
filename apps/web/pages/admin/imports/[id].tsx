import { useRouter } from 'next/router';
import { adminLayout } from '@/components/admin/AdminPage';
import { ImportDetail } from '@/components/admin/imports/ImportDetail';
import { rolesOf } from '@/lib/admin/areas';
import { staffPage } from '@/lib/staff/guard';

const ImportPage = () => {
  const { id } = useRouter().query;
  // With the key, a link to a different import starts with a new page state.
  return <ImportDetail key={String(id)} id={encodeURIComponent(String(id))} />;
};

ImportPage.getLayout = adminLayout;

export const getServerSideProps = staffPage(...rolesOf('/admin/imports'));

export default ImportPage;
