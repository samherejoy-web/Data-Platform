import { InputWithLabel, PasswordField } from '@/components/shared';
import GoogleReCAPTCHA from '@/components/shared/GoogleReCAPTCHA';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies, passwordPolicies } from '@/lib/common';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useRef, useState } from 'react';
import type ReCAPTCHA from 'react-google-recaptcha';
import * as Yup from 'yup';
import AgreeMessage from './AgreeMessage';
import SubmitButton from './SubmitButton';

const JoinUserSchema = Yup.object().shape({
  name: Yup.string().required().max(maxLengthPolicies.name),
  email: Yup.string().required().email().max(maxLengthPolicies.email),
  password: Yup.string()
    .required()
    .min(passwordPolicies.minLength)
    .max(maxLengthPolicies.password),
  team: Yup.string().required().min(3).max(maxLengthPolicies.team),
});

const Join = ({ recaptchaSiteKey }: { recaptchaSiteKey: string | null }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const [recaptchaToken, setRecaptchaToken] = useState('');
  const recaptchaRef = useRef<ReCAPTCHA>(null);

  const formik = useFormik({
    initialValues: { name: '', email: '', password: '', team: '' },
    validationSchema: JoinUserSchema,
    validateOnChange: false,
    validateOnBlur: false,
    onSubmit: async (values) => {
      try {
        const { confirmEmail } = await send<{ confirmEmail: boolean }>(
          'POST',
          '/api/auth/join',
          { ...values, recaptchaToken }
        );
        formik.resetForm();
        if (confirmEmail) {
          router.push('/auth/confirm-email');
        } else {
          toast.success(t('successfully-joined'));
          router.push('/auth/login');
        }
      } catch (error) {
        toast.error((error as Error).message);
      } finally {
        recaptchaRef.current?.reset();
      }
    },
  });

  return (
    <form onSubmit={formik.handleSubmit} noValidate className="space-y-4">
      <InputWithLabel
        type="text"
        label={t('name')}
        name="name"
        autoComplete="name"
        placeholder={t('your-name')}
        value={formik.values.name}
        error={formik.errors.name}
        onChange={formik.handleChange}
      />
      <InputWithLabel
        type="text"
        label={t('team')}
        name="team"
        autoComplete="organization"
        placeholder={t('team-name')}
        value={formik.values.team}
        error={formik.errors.team}
        onChange={formik.handleChange}
      />
      <InputWithLabel
        type="email"
        label={t('email')}
        name="email"
        autoComplete="email"
        placeholder={t('email-placeholder')}
        value={formik.values.email}
        error={formik.errors.email}
        onChange={formik.handleChange}
      />
      <PasswordField
        label={t('password')}
        name="password"
        autoComplete="new-password"
        placeholder={t('password')}
        value={formik.values.password}
        error={formik.errors.password}
        onChange={formik.handleChange}
      />
      <GoogleReCAPTCHA
        recaptchaRef={recaptchaRef}
        onChange={setRecaptchaToken}
        siteKey={recaptchaSiteKey}
      />
      <SubmitButton busy={formik.isSubmitting}>
        {t('create-account')}
      </SubmitButton>
      <AgreeMessage text={t('create-account')} />
    </form>
  );
};

export default Join;
