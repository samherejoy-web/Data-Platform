import SubmitButton from '@/components/auth/SubmitButton';
import { AuthLayout } from '@/components/layouts';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import type { GetServerSidePropsContext } from 'next';
import { useTranslation } from 'next-i18next';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import { useRouter } from 'next/router';
import { type FormEvent, type ReactElement, useState } from 'react';

// The link in the mail opens this page. Opening it changes nothing, because a mail scanner opens
// links too. The button uses the link.
const ConfirmEmailToken = ({ token }: { token: string }) => {
  const { t } = useTranslation('common');
  const router = useRouter();
  const [busy, setBusy] = useState(false);

  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      const { next } = await send<{ next: string }>(
        'POST',
        '/api/auth/confirm-email',
        { token }
      );
      await router.replace(next);
    } catch (error) {
      toast.error((error as Error).message);
      setBusy(false);
    }
  };

  return (
    <form onSubmit={confirm}>
      <SubmitButton busy={busy}>{t('confirm-my-email')}</SubmitButton>
    </form>
  );
};

ConfirmEmailToken.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout heading="confirm-email" description="confirm-email-click">
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async ({
  query,
  locale,
}: GetServerSidePropsContext) => {
  const { token } = query;
  if (typeof token !== 'string' || !token) {
    return { notFound: true };
  }
  return {
    props: {
      ...(locale ? await serverSideTranslations(locale, ['common']) : {}),
      token,
    },
  };
};

export default ConfirmEmailToken;
