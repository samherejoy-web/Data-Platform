import { useBrand } from '@/components/shell/BrandProvider';
import { buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { EnvelopeIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';

const Help = () => {
  const { t } = useTranslation('common');
  const { supportEmail } = useBrand();

  if (!supportEmail) return null;

  return (
    <Card
      className="flex-1"
      title={t('need-anything-else')}
      description={t('billing-assistance-message')}
    >
      <a href={`mailto:${supportEmail}`} className={buttonClass('secondary')}>
        {t('contact-support')}
        <EnvelopeIcon className="size-5" aria-hidden="true" />
      </a>
    </Card>
  );
};

export default Help;
