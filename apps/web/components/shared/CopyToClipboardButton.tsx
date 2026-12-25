import { ClipboardDocumentIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { copyToClipboard } from '@/lib/common';
import { Button } from '../ui/button';
import { toast } from '../ui/toast';
import { Tooltip } from '../ui/tooltip';

const CopyToClipboardButton = ({
  value,
  label,
}: {
  value: string;
  /** What the button copies. */
  label: string;
}) => {
  const { t } = useTranslation('common');

  const copy = async () => {
    try {
      await copyToClipboard(value);
      toast.success(t('copied-to-clipboard'));
    } catch {
      toast.error(t('copy-failed'));
    }
  };

  return (
    <Tooltip content={t('copy-to-clipboard')}>
      <Button
        aria-label={`${t('copy-to-clipboard')}: ${label}`}
        className="shrink-0 px-2.5"
        onClick={copy}
      >
        <ClipboardDocumentIcon className="size-5" aria-hidden="true" />
      </Button>
    </Tooltip>
  );
};

export default CopyToClipboardButton;
