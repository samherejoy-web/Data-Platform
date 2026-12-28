import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { Form, InputWithLabel } from '@/components/shared';
import GoogleReCAPTCHA from '@/components/shared/GoogleReCAPTCHA';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import env from '@/lib/env';
import { send } from '@/lib/send';
import { useFormik } from 'formik';
import type {
  GetServerSidePropsContext,
  InferGetServerSidePropsType,
} from 'next';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { type FormEvent, type ReactElement, useRef, useState } from 'react';
import type ReCAPTCHA from 'react-google-recaptcha';
import type { NextPageWithLayout } from 'types';
import * as Yup from 'yup';

type Props = { recaptchaSiteKey: string | null; onDone: () => void };

const Ask = ({ recaptchaSiteKey, onDone }: Props) => {
  const { t } = useTranslation('common');
  const recaptchaRef = useRef<ReCAPTCHA>(null);
  const [recaptchaToken, setRecaptchaToken] = useState('');
  const formik = useFormik({
    initialValues: { email: '' },
    validationSchema: Yup.object().shape({
      email: Yup.string().required().email().max(maxLengthPolicies.email),
    }),
    onSubmit: async (values) => {
      try {
        await send('POST', '/api/opt-out', { ...values, recaptchaToken });
        onDone();
      } catch (error) {
        toast.error((error as Error).message);
        recaptchaRef.current?.reset();
      }
    },
  });

  return (
    <Card>
      <Form formik={formik} className="space-y-4">
        <InputWithLabel
          type="email"
          label={t('email')}
          name="email"
          autoComplete="email"
          placeholder={t('email')}
          value={formik.values.email}
          error={formik.touched.email ? formik.errors.email : undefined}
          onChange={formik.handleChange}
        />
        <GoogleReCAPTCHA
          recaptchaRef={recaptchaRef}
          onChange={setRecaptchaToken}
          siteKey={recaptchaSiteKey}
        />
        <SubmitButton busy={formik.isSubmitting}>
          {t('opt-out-ask')}
        </SubmitButton>
      </Form>
    </Card>
  );
};

// Opening the link changes nothing, because a mail scanner opens links too. The button uses it.
const Confirm = ({ token, onDone }: { token: string; onDone: () => void }) => {
  const { t } = useTranslation('common');
  const [busy, setBusy] = useState(false);
  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await send('POST', '/api/opt-out/confirm', { token });
      onDone();
    } catch (error) {
      toast.error((error as Error).message);
      setBusy(false);
    }
  };

  return (
    <form onSubmit={confirm} className="space-y-4">
      <p className="text-mut">{t('opt-out-click')}</p>
      <SubmitButton busy={busy}>{t('opt-out-confirm')}</SubmitButton>
      <Link href="/opt-out" className="ui-link">
        {t('opt-out-again')}
      </Link>
    </form>
  );
};

const OptOut: NextPageWithLayout<
  InferGetServerSidePropsType<typeof getServerSideProps>
> = ({ token, recaptchaSiteKey }) => {
  const { t } = useTranslation('common');
  const [done, setDone] = useState(false);
  const onDone = () => setDone(true);

  return (
    <>
      {/* The region is there from the start, so a screen reader reads the new text. */}
      <p role="status">
        {done && (token ? t('opt-out-done') : t('opt-out-sent'))}
      </p>
      {!done && token && <Confirm token={token} onDone={onDone} />}
      {!done && !token && (
        <Ask recaptchaSiteKey={recaptchaSiteKey} onDone={onDone} />
      )}
    </>
  );
};

OptOut.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="opt-out" description="opt-out-text">
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async ({
  query,
  locale,
}: GetServerSidePropsContext) => ({
  props: {
    ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
    token: typeof query.token === 'string' ? query.token : '',
    recaptchaSiteKey: env.recaptcha.siteKey,
  },
});

export default OptOut;
