import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ArrowTopRightOnSquareIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';

const Help = () => {
  const { t } = useTranslation('common');
  const url = process.env.NEXT_PUBLIC_SUPPORT_URL;

  if (!url) return null;

  return (
    <Card
      className="flex-1"
      title={t('need-anything-else')}
      description={t('billing-assistance-message')}
    >
      <a
        href={url}
        className={buttonClass('secondary')}
        target="_blank"
        rel="noopener noreferrer"
      >
        {t('contact-support')}
        <ArrowTopRightOnSquareIcon className="size-5" aria-hidden="true" />
      </a>
    </Card>
  );
};

export default Help;
