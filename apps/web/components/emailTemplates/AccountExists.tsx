import type { Brand } from '@/components/shell/BrandProvider';
import env from '@/lib/env';
import { Link } from '@react-email/components';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const AccountExistsEmail = ({
  brand,
  subject,
}: {
  brand: Brand;
  subject: string;
}) => (
  <EmailLayout brand={brand} subject={subject}>
    <Paragraph>
      Somebody tried to create a {brand.name} account with this email address.
      You already have an account, so we changed nothing.
    </Paragraph>
    <Action brand={brand} href={`${env.appUrl}/auth/login`}>
      Sign in
    </Action>
    <Paragraph>
      If you do not know your password,{' '}
      <Link
        href={`${env.appUrl}/auth/forgot-password`}
        style={{ color: 'inherit', textDecoration: 'underline' }}
      >
        make a new password
      </Link>
      . If this was not you, no action is necessary.
    </Paragraph>
  </EmailLayout>
);

export default AccountExistsEmail;
