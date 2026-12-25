import { useTranslation } from 'next-i18next';
import Alert from './Alert';

const Error = ({ message }: { message?: string }) => {
  const { t } = useTranslation('common');
  return <Alert status="error">{message || t('unknown-error')}</Alert>;
};

export default Error;
