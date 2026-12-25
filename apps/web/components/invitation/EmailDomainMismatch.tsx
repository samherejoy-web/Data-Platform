import type { Invitation } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import SignOutHint from './SignOutHint';

const EmailDomainMismatch = ({
  invitation: { allowedDomains },
  emailDomain,
}: {
  invitation: Invitation;
  emailDomain: string;
}) => {
  const { t } = useTranslation('common');

  const allowedDomainsString =
    allowedDomains.length === 1
      ? `the domain: ${allowedDomains[0]}`
      : `one of the following domains: ${allowedDomains.join(', ')}`;

  return (
    <SignOutHint
      reason={t('email-domain-not-allowed', {
        emailDomain,
        allowedDomainsString,
      })}
      next={t('accept-invitation-email-domain-instruction')}
    />
  );
};

export default EmailDomainMismatch;
