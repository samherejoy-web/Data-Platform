import cn from 'classnames';
import { type InputHTMLAttributes, type ReactNode, forwardRef } from 'react';

type ToggleProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> & {
  /** The visible text. Without it, give `aria-label`. */
  label?: ReactNode;
};

const Row = ({ label, children }: { label: ReactNode; children: ReactNode }) =>
  label ? (
    <label className="flex min-h-[34px] cursor-pointer items-center gap-2.5 has-[:disabled]:cursor-default has-[:disabled]:text-mut">
      {children}
      <span>{label}</span>
    </label>
  ) : (
    children
  );

export const Checkbox = forwardRef<HTMLInputElement, ToggleProps>(
  ({ label, className, ...props }, ref) => (
    <Row label={label}>
      <input
        ref={ref}
        type="checkbox"
        className={cn('size-4 shrink-0 align-middle accent-act', className)}
        {...props}
      />
    </Row>
  )
);
Checkbox.displayName = 'Checkbox';

/** A setting that changes immediately. For a choice in a form, use Checkbox. */
export const Switch = forwardRef<HTMLInputElement, ToggleProps>(
  ({ label, className, ...props }, ref) => (
    <Row label={label}>
      <input
        ref={ref}
        type="checkbox"
        role="switch"
        className={cn(
          'relative h-6 w-10 shrink-0 cursor-pointer appearance-none rounded-full border border-lc bg-p2 transition-colors',
          'before:absolute before:left-[3px] before:top-[3px] before:size-4 before:rounded-full before:bg-ink before:transition-transform',
          'checked:border-act checked:bg-act checked:before:translate-x-4 checked:before:bg-bg',
          'disabled:cursor-default disabled:opacity-40',
          className
        )}
        {...props}
      />
    </Row>
  )
);
Switch.displayName = 'Switch';
