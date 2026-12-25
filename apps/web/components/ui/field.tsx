import cn from 'classnames';
import { type LabelHTMLAttributes, type ReactNode, useId } from 'react';

export const Label = ({
  className,
  ...props
}: LabelHTMLAttributes<HTMLLabelElement>) => (
  <label className={cn('block font-medium', className)} {...props} />
);

type ControlProps = {
  id: string;
  required?: boolean;
  'aria-invalid'?: true;
  'aria-describedby'?: string;
};

/** A label, a hint and an error text for one control. Give the properties to the control. */
export const Field = ({
  label,
  hint,
  error,
  required,
  children,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
  children: (props: ControlProps) => ReactNode;
}) => {
  const id = useId();
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`]
    .filter(Boolean)
    .join(' ');
  return (
    <div>
      <Label htmlFor={id} className="mb-1.5">
        {label}
        {required && <span aria-hidden="true">{' *'}</span>}
      </Label>
      {children({
        id,
        required,
        'aria-invalid': error ? true : undefined,
        'aria-describedby': describedBy || undefined,
      })}
      {hint && (
        <p id={`${id}-hint`} className="mt-1.5 text-sm text-mut">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1.5 text-sm text-no">
          {error}
        </p>
      )}
    </div>
  );
};
