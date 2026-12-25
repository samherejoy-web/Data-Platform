import { InputWithLabel } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { updateAccountSchema } from '@/lib/zod';
import { useFormik } from 'formik';
import { useTranslation } from 'next-i18next';
import { z } from 'zod';

/** One value of the account, with its own button. */
const UpdateField = ({
  name,
  title,
  description,
  placeholder,
  value,
  disabled,
  onSaved,
}: {
  name: 'name' | 'email';
  title: string;
  description: string;
  placeholder: string;
  value: string;
  disabled?: boolean;
  onSaved?: (value: string) => Promise<unknown>;
}) => {
  const { t } = useTranslation('common');

  const formik = useFormik({
    initialValues: { value },
    validateOnBlur: false,
    enableReinitialize: true,
    validate: (values) => {
      const { error } = updateAccountSchema.safeParse({ [name]: values.value });
      const text = error && z.flattenError(error).fieldErrors[name]?.[0];
      return text ? { value: text } : {};
    },
    onSubmit: async (values) => {
      try {
        await send('PUT', '/api/users', { [name]: values.value });
        await onSaved?.(values.value);
        toast.success(t('successfully-updated'));
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <form onSubmit={formik.handleSubmit} noValidate>
      <Card
        title={title}
        description={description}
        footer={
          <Button
            type="submit"
            variant="primary"
            busy={formik.isSubmitting}
            disabled={!formik.dirty || !formik.isValid}
          >
            {t('save-changes')}
          </Button>
        }
      >
        <div className="max-w-md">
          <InputWithLabel
            label={title}
            name="value"
            type={name === 'email' ? 'email' : 'text'}
            autoComplete={name}
            placeholder={placeholder}
            value={formik.values.value}
            error={formik.errors.value}
            onChange={formik.handleChange}
            disabled={disabled}
          />
        </div>
      </Card>
    </form>
  );
};

export default UpdateField;
