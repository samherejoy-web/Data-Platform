import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { ArrowUpTrayIcon } from '@heroicons/react/24/outline';
import type { User } from '@prisma/client';
import cn from 'classnames';
import { useTranslation } from 'next-i18next';
import { type DragEvent, type FormEvent, useEffect, useState } from 'react';

const UploadAvatar = ({ user }: { user: Pick<User, 'image' | 'name'> }) => {
  const { t } = useTranslation('common');
  const [dragging, setDragging] = useState(false);
  const [image, setImage] = useState(user.image);
  const [busy, setBusy] = useState(false);

  useEffect(() => setImage(user.image), [user.image]);

  const read = (file: File | undefined) => {
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      toast.error('File size too big (max 2MB)');
      return;
    }
    if (file.type !== 'image/png' && file.type !== 'image/jpeg') {
      toast.error('File type not supported (.png or .jpg only)');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => setImage(reader.result as string);
    reader.readAsDataURL(file);
  };

  const onDrag = (event: DragEvent, active: boolean) => {
    event.preventDefault();
    setDragging(active);
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await send('PUT', '/api/users', { image });
      toast.success(t('successfully-updated'));
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save}>
      <Card
        title={t('avatar')}
        description={`${t('custom-avatar')} ${t('avatar-type')}`}
        footer={
          <Button
            type="submit"
            variant="primary"
            disabled={!image || image === user.image}
            busy={busy}
          >
            {t('save-changes')}
          </Button>
        }
      >
        <input
          id="image"
          type="file"
          accept="image/png,image/jpeg"
          className="peer sr-only"
          onChange={(event) => read(event.target.files?.[0])}
        />
        <label
          htmlFor="image"
          onDragEnter={(event) => onDrag(event, true)}
          onDragOver={(event) => onDrag(event, true)}
          onDragLeave={(event) => onDrag(event, false)}
          onDrop={(event) => {
            onDrag(event, false);
            read(event.dataTransfer.files[0]);
          }}
          className={cn(
            'group relative flex size-24 cursor-pointer items-center justify-center overflow-hidden rounded-full border border-lc bg-p2 outline-2 outline-offset-2 outline-act hover:border-ink peer-focus-visible:outline',
            dragging && 'border-dashed !border-act'
          )}
        >
          <span className="sr-only">{t('choose-picture')}</span>
          {image && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={image}
              alt={user.name}
              className="absolute inset-0 size-full object-cover"
            />
          )}
          <span
            className={cn(
              'relative flex size-full items-center justify-center bg-p2',
              image && !dragging && 'opacity-0 group-hover:opacity-80'
            )}
          >
            <ArrowUpTrayIcon className="size-6 text-mut" aria-hidden="true" />
          </span>
        </label>
      </Card>
    </form>
  );
};

export default UploadAvatar;
