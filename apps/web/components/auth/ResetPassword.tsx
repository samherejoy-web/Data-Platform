import { InputWithLabel, PasswordField } from '@/components/shared';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies, passwordPolicies } from '@/lib/common';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import * as Yup from 'yup';
import SubmitButton from './SubmitButton';

/** `name` is null, or the name of an account that possibly a different person made. */
const ResetPassword = ({ name }: { name: string | null }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { token } = router.query as { token: string };

  const formik = useFormik({
    initialValues: { name: name ?? '', password: '', confirmPassword: '' },
    validationSchema: Yup.object().shape({
      ...(name !== null && {
        name: Yup.string().required().max(maxLengthPolicies.name),
      }),
      password: Yup.string()
        .required()
        .min(passwordPolicies.minLength)
        .max(maxLengthPolicies.password),
      confirmPassword: Yup.string()
        .max(maxLengthPolicies.password)
        .test(
          'passwords-match',
          t('passwords-must-match'),
          (value, context) => value === context.parent.password
        ),
    }),
    onSubmit: async ({ name: newName, password }) => {
      try {
        await send('POST', '/api/auth/reset-password', {
          token,
          password,
          ...(name !== null && { name: newName }),
        });
        formik.resetForm();
        toast.success(t('password-updated'));
        router.push('/auth/login');
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <Card>
      <form onSubmit={formik.handleSubmit} noValidate className="space-y-4">
        {name !== null && (
          <InputWithLabel
            type="text"
            label={t('name')}
            name="name"
            autoComplete="name"
            hint={t('check-your-name')}
            value={formik.values.name}
            error={formik.touched.name ? formik.errors.name : undefined}
            onChange={formik.handleChange}
          />
        )}
        <PasswordField
          label={t('new-password')}
          name="password"
          autoComplete="new-password"
          placeholder={t('new-password')}
          value={formik.values.password}
          error={formik.touched.password ? formik.errors.password : undefined}
          onChange={formik.handleChange}
        />
        <PasswordField
          label={t('confirm-password')}
          name="confirmPassword"
          autoComplete="new-password"
          placeholder={t('confirm-password')}
          value={formik.values.confirmPassword}
          error={
            formik.touched.confirmPassword
              ? formik.errors.confirmPassword
              : undefined
          }
          onChange={formik.handleChange}
        />
        <SubmitButton busy={formik.isSubmitting}>
          {t('reset-password')}
        </SubmitButton>
      </form>
    </Card>
  );
};

export default ResetPassword;
