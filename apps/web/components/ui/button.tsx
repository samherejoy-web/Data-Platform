import cn from 'classnames';
import { type ButtonHTMLAttributes, forwardRef } from 'react';

const variants = {
  primary:
    'border-ace bg-ac font-semibold text-on [&:not(:disabled)]:hover:bg-ach',
  secondary: 'border-lc bg-p1 text-ink hover:bg-p2',
  danger:
    'border-no bg-no font-semibold text-on-no enabled:hover:brightness-110',
  ghost: 'border-transparent text-ink hover:bg-p2',
};

export type ButtonVariant = keyof typeof variants;

/** The classes of a button, for a link that looks like a button. */
export const buttonClass = (
  variant: ButtonVariant = 'secondary',
  className?: string
) =>
  cn(
    'inline-flex min-h-9 items-center justify-center gap-2 rounded-[7px] border px-3.5 py-1.5',
    'transition disabled:cursor-default disabled:opacity-40',
    variants[variant],
    className
  );

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  /** Work is in progress. The button keeps its focus, but a click does nothing. */
  busy?: boolean;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  (
    { variant, busy = false, className, onClick, type = 'button', ...props },
    ref
  ) => (
    <button
      ref={ref}
      type={type}
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      onClick={busy ? (event) => event.preventDefault() : onClick}
      className={buttonClass(variant, cn(busy && 'cursor-progress', className))}
      {...props}
    />
  )
);
Button.displayName = 'Button';
