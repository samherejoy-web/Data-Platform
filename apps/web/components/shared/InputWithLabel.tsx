import type { InputHTMLAttributes, ReactNode } from 'react';
import { Field } from '../ui/field';
import { Input } from '../ui/input';

export type InputWithLabelProps = InputHTMLAttributes<HTMLInputElement> & {
  label: string;
  error?: string;
  hint?: ReactNode;
};

const InputWithLabel = ({
  label,
  error,
  hint,
  required,
  ...rest
}: InputWithLabelProps) => (
  <Field label={label} error={error} hint={hint} required={required}>
    {(props) => <Input {...rest} {...props} />}
  </Field>
);

export default InputWithLabel;
