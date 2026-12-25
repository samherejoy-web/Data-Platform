import {
  Error as ErrorMessage,
  InputWithLabel,
  Loading,
  PasswordField,
} from '@/components/shared';
import GoogleReCAPTCHA from '@/components/shared/GoogleReCAPTCHA';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies, passwordPolicies } from '@/lib/common';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import useInvitation from 'hooks/useInvitation';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useRef, useState } from 'react';
import type ReCAPTCHA from 'react-google-recaptcha';
import * as Yup from 'yup';
import AgreeMessage from './AgreeMessage';
import SubmitButton from './SubmitButton';

const JoinUserSchema = Yup.object().shape({
  name: Yup.string().required().max(maxLengthPolicies.name),
  password: Yup.string()
    .required()
    .min(passwordPolicies.minLength)
    .max(maxLengthPolicies.password),
  sentViaEmail: Yup.boolean().required(),
  email: Yup.string()
    .max(maxLengthPolicies.email)
    .when('sentViaEmail', {
      is: false,
      then: (schema) => schema.required().email().max(maxLengthPolicies.email),
    }),
});

const JoinWithInvitation = ({
  inviteToken,
  recaptchaSiteKey,
}: {
  inviteToken: string;
  recaptchaSiteKey: string | null;
}) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { error, invitation } = useInvitation();
  const [recaptchaToken, setRecaptchaToken] = useState('');
  const recaptchaRef = useRef<ReCAPTCHA>(null);

  const formik = useFormik({
    initialValues: {
      name: '',
      email: '',
      password: '',
      sentViaEmail: invitation?.sentViaEmail ?? true,
    },
    validationSchema: JoinUserSchema,
    enableReinitialize: true,
    validateOnChange: false,
    validateOnBlur: false,
    onSubmit: async (values) => {
      try {
        const { confirmEmail } = await send<{ confirmEmail: boolean }>(
          'POST',
          '/api/auth/join',
          { ...values, recaptchaToken, inviteToken }
        );
        formik.resetForm();
        if (confirmEmail) {
          router.push('/auth/confirm-email');
        } else {
          toast.success(t('successfully-joined'));
          router.push(`/auth/login?token=${inviteToken}`);
        }
      } catch (error) {
        toast.error((error as Error).message);
      } finally {
        recaptchaRef.current?.reset();
      }
    },
  });

  if (error) return <ErrorMessage message={error.message} />;
  if (!invitation) return <Loading />;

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
      {invitation.sentViaEmail ? (
        <InputWithLabel
          type="email"
          label={t('email')}
          value={invitation.email!}
          disabled
        />
      ) : (
        <InputWithLabel
          type="email"
          label={t('email')}
          name="email"
          autoComplete="email"
          placeholder={t('email')}
          value={formik.values.email}
          error={formik.errors.email}
          onChange={formik.handleChange}
        />
      )}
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

export default JoinWithInvitation;
