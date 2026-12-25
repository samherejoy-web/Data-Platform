import { buttonClass } from '@/components/ui/button';
import type { Invitation } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';

const NotAuthenticated = ({ invitation }: { invitation: Invitation }) => {
  const { t } = useTranslation('common');

  return (
    <>
      <p>{t('invite-create-account')}</p>
      <div className="space-y-2.5">
        <Link
          href={`/auth/join?token=${invitation.token}`}
          className={buttonClass('primary', 'w-full')}
        >
          {t('create-a-new-account')}
        </Link>
        <Link
          href={`/auth/login?token=${invitation.token}`}
          className={buttonClass('secondary', 'w-full')}
        >
          {t('login')}
        </Link>
      </div>
    </>
  );
};

export default NotAuthenticated;
