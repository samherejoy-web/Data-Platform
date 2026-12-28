import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import type { ReactNode } from 'react';
import PageTitle from '../shared/PageTitle';
import { BrandMark } from '../shell/AppShell';

/** The frame of the pages that work without a session. */
export default function AuthLayout({
  children,
  heading,
  description,
  wide = false,
}: {
  children?: ReactNode;
  heading?: string;
  description?: string;
  wide?: boolean;
}) {
  const { t } = useTranslation('common');

  return (
    <main
      id="content"
      tabIndex={-1}
      className={cn(
        'mx-auto flex min-h-dvh w-full flex-col justify-center px-[18px] py-12 !outline-none',
        wide ? 'max-w-2xl' : 'max-w-[440px]'
      )}
    >
      <div className="mb-7 flex min-w-0 text-[17px] font-semibold">
        <BrandMark />
      </div>
      {heading && (
        <>
          <PageTitle title={t(heading)} />
          <h1 className="text-2xl font-semibold leading-tight">{t(heading)}</h1>
        </>
      )}
      {description && <p className="mt-1.5 text-mut">{t(description)}</p>}
      <div className={heading && 'mt-6'}>{children}</div>
      {heading !== 'opt-out' && (
        <footer className="mt-10 text-sm">
          <Link href="/opt-out" className="ui-link">
            {t('opt-out')}
          </Link>
        </footer>
      )}
    </main>
  );
}
