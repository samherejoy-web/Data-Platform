import type { Brand } from '@/components/shell/BrandProvider';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const MagicLinkEmail = ({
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
      Click the button below to log in to your {brand.name} account. This button
      will expire in 60 minutes.
    </Paragraph>
    <Action brand={brand} href={url}>
      Log in to {brand.name}
    </Action>
    <Paragraph>
      If you did not request this email, you can safely ignore it.
    </Paragraph>
  </EmailLayout>
);

export default MagicLinkEmail;
