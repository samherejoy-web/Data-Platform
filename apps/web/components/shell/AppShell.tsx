import { Bars3Icon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import Link from 'next/link';
import { useRouter } from 'next/router';
import { type ReactNode, useState } from 'react';
import { Button } from '../ui/button';
import { Dialog } from '../ui/dialog';
import { useBrand } from './BrandProvider';

export type NavItem = { label: string; href: string };

export type ShellProps = {
  nav: NavItem[];
  /** The right end of the header, for example the team list and the user menu. */
  actions?: ReactNode;
  homeHref?: string;
  menuLabel?: string;
  navLabel?: string;
  skipLabel?: string;
  children: ReactNode;
};

const NavList = ({
  nav,
  label,
  vertical,
  onNavigate,
}: {
  nav: NavItem[];
  label: string;
  vertical?: boolean;
  onNavigate?: () => void;
}) => {
  const path = useRouter().asPath.split(/[?#]/)[0];
  // The longest address that fits is the current page, so /admin does not hide /admin/fields.
  const current = nav
    .map(({ href }) => href)
    .filter((href) => path === href || path.startsWith(`${href}/`))
    .sort((a, b) => b.length - a.length)[0];
  return (
    <nav aria-label={label}>
      <ul className={cn('flex gap-1', vertical && 'flex-col')}>
        {nav.map(({ label, href }) => (
          <li key={href}>
            <Link
              href={href}
              onClick={onNavigate}
              aria-current={href === current ? 'page' : undefined}
              className="block whitespace-nowrap rounded-[7px] px-3 py-1.5 text-mut !-outline-offset-2 hover:bg-p2 hover:text-ink aria-[current=page]:bg-p2 aria-[current=page]:font-semibold aria-[current=page]:text-ink"
            >
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
};

/** The logo, or the name if the brand has no logo. The parent needs `flex min-w-0`. */
export const BrandMark = () => {
  const { name, logoUrl } = useBrand();
  return logoUrl ? (
    // The logo has no fixed size, and next/image does not change small files here.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={logoUrl}
      alt={name}
      className="max-h-7 max-w-40 object-contain"
    />
  ) : (
    <span className="truncate">{name}</span>
  );
};

/** The common frame of AppShell and AdminShell. */
export const ShellFrame = ({
  nav,
  actions,
  homeHref = '/',
  menuLabel = 'Menu',
  navLabel = 'Main',
  skipLabel = 'Skip to content',
  sideNav = false,
  badge,
  children,
}: ShellProps & { sideNav?: boolean; badge?: ReactNode }) => {
  const [menuOpen, setMenuOpen] = useState(false);
  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#content"
        className="sr-only z-30 rounded-[7px] bg-p2 px-3.5 py-2 focus:not-sr-only focus:!absolute focus:left-3 focus:top-2"
      >
        {skipLabel}
      </a>
      <header className="flex min-h-14 items-center gap-2 border-b border-ln bg-p1 px-[18px] py-2.5 sm:gap-4">
        <Button
          className="max-sm:px-2 md:hidden"
          onClick={() => setMenuOpen(true)}
        >
          <Bars3Icon className="size-5" aria-hidden="true" />
          {/* A narrow phone needs the space for the brand name. */}
          <span className="max-sm:sr-only">{menuLabel}</span>
        </Button>
        <Link
          href={homeHref}
          className="flex min-w-0 items-center gap-2 text-[17px] font-semibold"
        >
          <BrandMark />
        </Link>
        {badge}
        {!sideNav && (
          <div className="hidden min-w-0 overflow-x-auto md:block">
            <NavList nav={nav} label={navLabel} />
          </div>
        )}
        {actions && (
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {actions}
          </div>
        )}
      </header>
      <div className="flex flex-1">
        {sideNav && (
          <div className="hidden w-56 shrink-0 border-r border-ln bg-p1 px-3 py-[18px] md:block">
            <NavList nav={nav} label={navLabel} vertical />
          </div>
        )}
        <main
          id="content"
          tabIndex={-1}
          className="min-w-0 flex-1 px-[18px] py-[22px] !outline-none"
        >
          {children}
        </main>
      </div>
      <Dialog
        open={menuOpen}
        onOpenChange={setMenuOpen}
        title={menuLabel}
        placement="side"
      >
        <NavList
          nav={nav}
          label={navLabel}
          vertical
          onNavigate={() => setMenuOpen(false)}
        />
      </Dialog>
    </div>
  );
};

/** The frame of the customer pages: the navigation is in the header. */
export const AppShell = (props: ShellProps) => <ShellFrame {...props} />;
