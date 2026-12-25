import cn from 'classnames';
import type { ReactNode } from 'react';

const titles = {
  loading: 'Loading…',
  empty: 'Nothing here yet',
  error: 'This did not load',
};

/** Fills the place of content that is not there. */
export const PageState = ({
  kind,
  title = titles[kind],
  description,
  action,
  silent = false,
  className,
}: {
  kind: keyof typeof titles;
  title?: ReactNode;
  description?: ReactNode;
  /** A button or a link for the next step. */
  action?: ReactNode;
  /** The parent has its own status element, so a screen reader does not read this one. */
  silent?: boolean;
  className?: string;
}) => (
  <div
    role={
      silent
        ? undefined
        : { loading: 'status', empty: undefined, error: 'alert' }[kind]
    }
    aria-hidden={silent || undefined}
    className={cn('px-[18px] py-[52px] text-center text-mut', className)}
  >
    {kind === 'loading' && (
      <span
        aria-hidden="true"
        className="mx-auto mb-3.5 block size-6 animate-spin rounded-full border-2 border-ln border-t-act"
      />
    )}
    <p className={cn('font-medium', kind === 'error' ? 'text-no' : 'text-ink')}>
      {title}
    </p>
    {description && (
      <p className="mx-auto mt-1 max-w-[60ch] text-balance">{description}</p>
    )}
    {action && <div className="mt-3.5">{action}</div>}
  </div>
);
