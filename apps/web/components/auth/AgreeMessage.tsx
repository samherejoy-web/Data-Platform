import { useTranslation } from 'next-i18next';
import Link from 'next/link';

// The server reads the two links at run time. See env.legal.
export type LegalLinks = { terms: string | null; privacy: string | null };

const AgreeMessage = ({ text, legal }: { text: string; legal: LegalLinks }) => {
  const { t } = useTranslation('common');
  const links = (['terms', 'privacy'] as const).filter((name) => legal[name]);

  if (!links.length) {
    return null;
  }

  return (
    <p className="text-sm text-center">
      {t('agree-message-part', { button: text })}{' '}
      {links.map((name, index) => (
        <span key={name}>
          {index > 0 && ` ${t('and')} `}
          <Link
            rel="noopener noreferrer"
            target="_blank"
            href={legal[name] as string}
            className="font-medium text-primary hover:text-[color-mix(in_oklab,oklch(var(--p)),black_7%)]"
          >
            {t(name)}
          </Link>
        </span>
      ))}
    </p>
  );
};

export default AgreeMessage;
