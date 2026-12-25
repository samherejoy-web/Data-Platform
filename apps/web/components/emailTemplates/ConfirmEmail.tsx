import type { Brand } from '@/components/shell/BrandProvider';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const ConfirmEmail = ({
  brand,
  subject,
  url,
}: {
  brand: Brand;
  subject: string;
  url: string;
}) => (
  <EmailLayout brand={brand} subject={subject}>
    <Paragraph>
      Thank you for signing up for {brand.name}. To confirm your account, open
      the page below and click the button on it.
    </Paragraph>
    <Action brand={brand} href={url}>
      Confirm your email
    </Action>
    <Paragraph>
      If you did not create an account, no further action is required.
    </Paragraph>
  </EmailLayout>
);

export default ConfirmEmail;
