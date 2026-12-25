import { PageTitle, SectionHeader } from '@/components/shared';
import type { User } from '@prisma/client';
import { useSession } from 'next-auth/react';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import UpdateField from './UpdateField';
import UploadAvatar from './UploadAvatar';

const UpdateAccount = ({
  user,
  allowEmailChange,
}: {
  user: Pick<User, 'email' | 'name' | 'image'>;
  allowEmailChange: boolean;
}) => {
  const { t } = useTranslation('common');
  const { update } = useSession();
  const router = useRouter();

  return (
    <div className="space-y-[18px]">
      <PageTitle title={t('account')} />
      <SectionHeader level="h1" title={t('account')} />
      <UpdateField
        name="name"
        title={t('name')}
        description={t('name-appearance')}
        placeholder={t('your-name')}
        value={user.name}
        onSaved={async (name) => {
          await update({ name });
          router.replace('/settings/account');
        }}
      />
      <UpdateField
        name="email"
        title={t('email-address')}
        description={t('email-address-description')}
        placeholder={t('your-email')}
        value={user.email}
        disabled={!allowEmailChange}
      />
      <UploadAvatar user={user} />
    </div>
  );
};

export default UpdateAccount;
