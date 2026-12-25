import { Button } from '@/components/ui/button';
import { useCustomSignOut } from 'hooks/useCustomSignout';
import { useTranslation } from 'next-i18next';

/** The invitation is for a different account. */
const SignOutHint = ({ reason, next }: { reason: string; next: string }) => {
  const { t } = useTranslation('common');
  const signOut = useCustomSignOut();

  return (
    <>
      <p className="[overflow-wrap:anywhere]">{reason}</p>
      <p>{next}</p>
      <Button className="w-full" onClick={signOut}>
        {t('logout')}
      </Button>
    </>
  );
};

export default SignOutHint;
