import { SessionProvider } from 'next-auth/react';
import { appWithTranslation } from 'next-i18next';
import App, { type AppContext } from 'next/app';
import Head from 'next/head';
import { useEffect, useState } from 'react';
import type { AppPropsWithLayout } from 'types';

import '@boxyhq/react-ui/dist/react-ui.css';
import '../styles/globals.css';
import '../styles/tokens.css';
import '../styles/sso-library.css';
import { AccountLayout } from '@/components/layouts';
import { BrandProvider, useBrand } from '@/components/shell/BrandProvider';
import { Toaster } from '@/components/ui/toast';
import type { RawBrand } from '@/lib/brand';
import { letterIcon } from '@/lib/letter-icon';

// `brand` is undefined if this render has no answer about it, and null if the brand is the default.
type Props = AppPropsWithLayout & { brand?: RawBrand };

const BrandHead = () => {
  const brand = useBrand();
  return (
    <Head>
      <title key="title">{brand.name}</title>
      <meta name="viewport" content="width=device-width, initial-scale=1" />
      <link
        key="icon"
        rel="icon"
        href={brand.faviconUrl ?? letterIcon(brand)}
      />
    </Head>
  );
};

function MyApp({ Component, pageProps, brand: given }: Props) {
  const { session, ...props } = pageProps;
  const [brand, setBrand] = useState(given);

  useEffect(() => {
    if (given !== undefined) setBrand(given);
  }, [given]);

  useEffect(() => {
    if (brand !== undefined) return;
    // The server made this page during the build, for example the 404 page.
    fetch('/api/brand')
      .then((response) => response.json())
      .then(({ data }) => setBrand(data ?? null))
      .catch(() => setBrand(null));
  }, [brand]);

  const getLayout =
    Component.getLayout || ((page) => <AccountLayout>{page}</AccountLayout>);

  return (
    <SessionProvider session={session}>
      <BrandProvider brand={brand}>
        <BrandHead />
        {getLayout(<Component {...props} />)}
        <Toaster />
      </BrandProvider>
    </SessionProvider>
  );
}

MyApp.getInitialProps = async (context: AppContext) => {
  const props = await App.getInitialProps(context);
  // Not in the browser, and not for a page that the build makes. Such a page has no visitor yet.
  if (
    typeof window !== 'undefined' ||
    process.env.NEXT_PHASE === 'phase-production-build'
  )
    return props;
  const { publicBrand } = await import('@/lib/brand');
  return { ...props, brand: await publicBrand() };
};

export default appWithTranslation<never>(MyApp);
