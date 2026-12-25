import { EyeIcon, EyeSlashIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import { Field } from '../ui/field';
import { Input } from '../ui/input';
import type { InputWithLabelProps } from './InputWithLabel';

/** A password input with a button that shows the text. */
const PasswordField = ({
  label,
  error,
  hint,
  ...rest
}: Omit<InputWithLabelProps, 'type' | 'required'>) => {
  const { t } = useTranslation('common');
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeSlashIcon : EyeIcon;
  return (
    <Field label={label} error={error} hint={hint}>
      {(props) => (
        <div className="relative">
          <Input
            {...rest}
            {...props}
            type={visible ? 'text' : 'password'}
            className="pr-11"
          />
          <button
            type="button"
            aria-label={t('show-password')}
            aria-pressed={visible}
            onClick={() => setVisible(!visible)}
            className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-[7px] text-mut !-outline-offset-2 hover:text-ink"
          >
            <Icon className="size-5" aria-hidden="true" />
          </button>
        </div>
      )}
    </Field>
  );
};

export default PasswordField;
