import { PasswordField } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies, passwordPolicies } from '@/lib/common';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import { useTranslation } from 'next-i18next';
import * as Yup from 'yup';

const schema = Yup.object().shape({
  currentPassword: Yup.string().required().max(maxLengthPolicies.password),
  newPassword: Yup.string()
    .required()
    .min(passwordPolicies.minLength)
    .max(maxLengthPolicies.password),
});

const UpdatePassword = () => {
  const { t } = useTranslation('common');

  const formik = useFormik({
    initialValues: { currentPassword: '', newPassword: '' },
    validationSchema: schema,
    onSubmit: async (values) => {
      try {
        await send('PUT', '/api/password', values);
        toast.success(t('successfully-updated'));
        formik.resetForm();
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <form onSubmit={formik.handleSubmit} noValidate>
      <Card
        title={t('password')}
        description={t('change-password-text')}
        footer={
          <Button
            type="submit"
            variant="primary"
            busy={formik.isSubmitting}
            disabled={!formik.dirty || !formik.isValid}
          >
            {t('change-password')}
          </Button>
        }
      >
        <div className="max-w-md space-y-4">
          <PasswordField
            label={t('current-password')}
            name="currentPassword"
            autoComplete="current-password"
            placeholder={t('current-password')}
            value={formik.values.currentPassword}
            error={
              formik.touched.currentPassword
                ? formik.errors.currentPassword
                : undefined
            }
            onChange={formik.handleChange}
          />
          <PasswordField
            label={t('new-password')}
            name="newPassword"
            autoComplete="new-password"
            placeholder={t('new-password')}
            value={formik.values.newPassword}
            error={
              formik.touched.newPassword ? formik.errors.newPassword : undefined
            }
            onChange={formik.handleChange}
          />
        </div>
      </Card>
    </form>
  );
};

export default UpdatePassword;
