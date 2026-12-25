import { useTranslation } from 'next-i18next';
import SignOutHint from './SignOutHint';

const EmailMismatch = ({ email }: { email: string }) => {
  const { t } = useTranslation('common');
  return (
    <SignOutHint
      reason={t('email-mismatch-error', { email })}
      next={t('accept-invitation-email-instruction')}
    />
  );
};

export default EmailMismatch;
