import Head from 'next/head';
import { useBrand } from '../shell/BrandProvider';

/** The title of the browser tab, with the name of the brand. */
const PageTitle = ({ title }: { title: string }) => {
  const { name } = useBrand();
  return (
    <Head>
      <title key="title">{`${title} | ${name}`}</title>
    </Head>
  );
};

export default PageTitle;
