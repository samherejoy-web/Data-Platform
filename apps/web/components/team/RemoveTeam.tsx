import { ConfirmAction } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useState } from 'react';

const RemoveTeam = ({
  team,
  allowDelete,
}: {
  team: Team;
  allowDelete: boolean;
}) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const [asking, setAsking] = useState(false);

  const removeTeam = async () => {
    await send('DELETE', `/api/teams/${team.slug}`);
    toast.success(t('team-removed-successfully'));
    await router.push('/teams');
  };

  return (
    <>
      <Card
        title={t('remove-team')}
        description={
          allowDelete ? t('remove-team-warning') : t('remove-team-restricted')
        }
        footer={
          allowDelete && (
            <Button variant="danger" onClick={() => setAsking(true)}>
              {t('remove-team')}
            </Button>
          )
        }
      />
      <ConfirmAction
        open={asking}
        onOpenChange={setAsking}
        onConfirm={removeTeam}
        title={t('remove-team')}
        description={t('remove-team-confirmation')}
        confirmLabel={t('delete')}
      />
    </>
  );
};

export default RemoveTeam;
