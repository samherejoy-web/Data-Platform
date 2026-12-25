import cn from 'classnames';
import {
  type InputHTMLAttributes,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
  forwardRef,
} from 'react';

const field =
  'w-full rounded-[7px] border border-lc bg-bg px-3 text-ink placeholder:text-mut ' +
  'aria-[invalid=true]:border-no disabled:cursor-default disabled:opacity-40';

export const Input = forwardRef<
  HTMLInputElement,
  InputHTMLAttributes<HTMLInputElement>
>(({ className, ...props }, ref) => (
  <input ref={ref} className={cn(field, 'h-[38px]', className)} {...props} />
));
Input.displayName = 'Input';

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  TextareaHTMLAttributes<HTMLTextAreaElement>
>(({ className, rows = 3, ...props }, ref) => (
  <textarea
    ref={ref}
    rows={rows}
    className={cn(field, 'block py-2', className)}
    {...props}
  />
));
Textarea.displayName = 'Textarea';

/** The select of the browser. It works with the keyboard and on a phone without more code. */
export const Select = forwardRef<
  HTMLSelectElement,
  SelectHTMLAttributes<HTMLSelectElement>
>(({ className, ...props }, ref) => (
  <select ref={ref} className={cn(field, 'h-[38px]', className)} {...props} />
));
Select.displayName = 'Select';
