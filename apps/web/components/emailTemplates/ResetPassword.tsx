import type { Brand } from '@/components/shell/BrandProvider';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const ResetPasswordEmail = ({
  brand,
  subject,
  url,
  email,
}: {
  brand: Brand;
  subject: string;
  url: string;
  email: string;
}) => (
  <EmailLayout brand={brand} subject={subject}>
    <Paragraph>
      We received a request to reset the password for the {brand.name} account
      associated with {email}.
    </Paragraph>
    <Action brand={brand} href={url}>
      Reset your password
    </Action>
    <Paragraph>
      Please ignore this email if you did not request a password reset. No
      changes have been made to your account.
    </Paragraph>
    <Paragraph>
      This link will expire in 60 minutes. After that, you will need to request
      another password reset.
    </Paragraph>
  </EmailLayout>
);

export default ResetPasswordEmail;
