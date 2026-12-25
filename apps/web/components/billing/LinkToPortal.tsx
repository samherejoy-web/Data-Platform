import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { ArrowTopRightOnSquareIcon } from '@heroicons/react/24/outline';
import type { Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';

const LinkToPortal = ({ team }: { team: Team }) => {
  const [busy, setBusy] = useState(false);
  const { t } = useTranslation('common');

  const openPortal = async () => {
    setBusy(true);
    try {
      const { url } = await send<{ url: string }>(
        'POST',
        `/api/teams/${team.slug}/payments/create-portal-link`
      );
      window.open(url, '_blank', 'noopener,noreferrer');
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      className="flex-1"
      title={t('manage-subscription')}
      description={t('manage-billing-information')}
    >
      <Button busy={busy} onClick={openPortal}>
        {t('billing-portal')}
        <ArrowTopRightOnSquareIcon className="size-5" aria-hidden="true" />
      </Button>
    </Card>
  );
};

export default LinkToPortal;
