import type { Brand } from '@/components/shell/BrandProvider';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const OptOut = ({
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
      Somebody asked {brand.name} to remove the data that belongs to this email
      address. To confirm, open the page below and click the button on it. The
      link works one time, and for 48 hours.
    </Paragraph>
    <Action brand={brand} href={url}>
      Remove my data
    </Action>
    <Paragraph>
      We send this email to each address that somebody writes on the page. It
      does not mean that we have data about you. If you did not ask for this, do
      nothing.
    </Paragraph>
  </EmailLayout>
);

export default OptOut;
