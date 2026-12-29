import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import type { GetServerSidePropsContext } from 'next';
import Link from 'next/link';
import { type FormEvent, type ReactElement, useEffect, useState } from 'react';
import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { Loading } from '@/components/shared';
import env from '@/lib/env';
import { send } from '@/lib/send';

const URL = '/api/auth/idp-login';
const fail = () => window.location.assign('/auth/login?error=sso-failed');

type Answer = { email: string; ticket: string };

// The SSO library sends the browser here after a sign-in that started at the identity provider.
// A stranger can send a link to this page, so it shows the account and asks.
export default function SAMLIdPLogin({
  code,
  next,
}: {
  code: string;
  next: string;
}) {
  const { t } = useTranslation('common');
  const [answer, setAnswer] = useState<Answer>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    send<Answer>('POST', URL, { code }).then(setAnswer, fail);
  }, [code]);

  if (!answer) return <Loading />;

  const agree = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    send('POST', URL, { ticket: answer.ticket }).then(
      () => window.location.assign(next),
      fail
    );
  };

  return (
    <form onSubmit={agree}>
      <SubmitButton busy={busy}>
        {t('idp-login-account', { email: answer.email })}
      </SubmitButton>
      <p className="mt-5">
        <Link href="/" className="ui-link">
          {t('cancel')}
        </Link>
      </p>
    </form>
  );
}

SAMLIdPLogin.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="idp-login" description="idp-login-description">
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async ({
  query,
  locale,
}: GetServerSidePropsContext) => {
  if (typeof query.code !== 'string' || !query.code) {
    return { notFound: true };
  }
  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      code: query.code,
      next: env.redirectIfAuthenticated,
    },
  };
};
