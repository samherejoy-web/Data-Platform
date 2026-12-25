import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import type { Invitation, Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useState } from 'react';

const AcceptInvitation = ({
  invitation,
}: {
  invitation: Invitation & { team: Team };
}) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const [busy, setBusy] = useState(false);

  const accept = async () => {
    setBusy(true);
    try {
      await send('PUT', `/api/teams/${invitation.team.slug}/invitations`, {
        inviteToken: invitation.token,
      });
      await router.push('/dashboard');
    } catch (error) {
      toast.error((error as Error).message);
      setBusy(false);
    }
  };

  return (
    <>
      <p>{t('accept-invite')}</p>
      <Button variant="primary" className="w-full" busy={busy} onClick={accept}>
        {t('accept-invitation')}
      </Button>
    </>
  );
};

export default AcceptInvitation;
