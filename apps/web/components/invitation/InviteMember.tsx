import { Dialog } from '@/components/ui/dialog';
import type { Team } from '@prisma/client';
import { useTranslation } from 'next-i18next';
import InviteViaEmail from './InviteViaEmail';
import InviteViaLink from './InviteViaLink';

const InviteMember = ({
  visible,
  setVisible,
  team,
}: {
  team: Team;
  visible: boolean;
  setVisible: (visible: boolean) => void;
}) => {
  const { t } = useTranslation('common');

  return (
    <Dialog
      open={visible}
      onOpenChange={setVisible}
      title={t('invite-new-member')}
    >
      <div className="space-y-5 divide-y divide-ln [&>*+*]:pt-5">
        <InviteViaEmail setVisible={setVisible} team={team} />
        <InviteViaLink team={team} />
      </div>
    </Dialog>
  );
};

export default InviteMember;
