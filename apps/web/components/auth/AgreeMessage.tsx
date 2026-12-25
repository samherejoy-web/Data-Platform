import { useTranslation } from 'next-i18next';
import { useBrand } from '../shell/BrandProvider';

const AgreeMessage = ({ text }: { text: string }) => {
  const { t } = useTranslation('common');
  const { termsUrl, privacyUrl } = useBrand();
  const links = [
    { name: t('terms'), url: termsUrl },
    { name: t('privacy'), url: privacyUrl },
  ].filter(({ url }) => url);

  if (!links.length) return null;

  return (
    <p className="text-sm text-mut">
      {t('agree-message-part', { button: text })}{' '}
      {links.map(({ name, url }, index) => (
        <span key={name}>
          {index > 0 && ` ${t('and')} `}
          <a
            rel="noopener noreferrer"
            target="_blank"
            href={url as string}
            className="ui-link"
          >
            {name}
          </a>
        </span>
      ))}
    </p>
  );
};

export default AgreeMessage;
