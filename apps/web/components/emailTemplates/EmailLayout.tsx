import type { Brand } from '@/components/shell/BrandProvider';
import env from '@/lib/env';
import {
  Body,
  Button,
  Container,
  Head,
  Hr,
  Html,
  Img,
  Link,
  Preview,
  Section,
  Text,
} from '@react-email/components';
import type { ReactNode } from 'react';

// The colours of styles/tokens.css. A mail program does not read CSS variables.
const BG = '#181311';
const PANEL = '#201a17';
const LINE = '#3b312c';
const INK = '#f5eeea';
const MUTED = '#b5a79f';

export const Paragraph = ({ children }: { children: ReactNode }) => (
  <Text style={{ color: INK, fontSize: 15, lineHeight: '22px' }}>
    {children}
  </Text>
);

/** The main link of an email. The brand is checked, so its colours are safe in the style. */
export const Action = ({
  brand,
  href,
  children,
}: {
  brand: Brand;
  href: string;
  children: ReactNode;
}) => (
  <Section style={{ margin: '24px 0' }}>
    <Button
      href={href}
      style={{
        backgroundColor: brand.accent,
        color: brand.accentInk,
        borderRadius: 7,
        fontSize: 15,
        fontWeight: 600,
        padding: '10px 18px',
      }}
    >
      {children}
    </Button>
  </Section>
);

// Many mail programs do not show an SVG file.
const logoOf = ({ logoUrl }: Brand) =>
  logoUrl && !logoUrl.endsWith('.svg') ? `${env.appUrl}${logoUrl}` : null;

const EmailLayout = ({
  brand,
  subject,
  children,
}: {
  brand: Brand;
  subject: string;
  children: ReactNode;
}) => {
  const logo = logoOf(brand);
  return (
    <Html lang="en">
      <Head>
        <meta name="color-scheme" content="dark" />
        <meta name="supported-color-schemes" content="dark" />
        <title>{subject}</title>
      </Head>
      <Preview>{subject}</Preview>
      <Body
        style={{
          backgroundColor: BG,
          color: INK,
          fontFamily: "'Hanken Grotesk', system-ui, Arial, sans-serif",
          margin: 0,
          padding: '32px 12px',
        }}
      >
        <Container
          style={{
            backgroundColor: PANEL,
            border: `1px solid ${LINE}`,
            borderRadius: 12,
            maxWidth: 480,
            padding: 24,
          }}
        >
          {logo ? (
            <Img src={logo} height="28" alt={brand.name} />
          ) : (
            <Text
              style={{ color: INK, fontSize: 17, fontWeight: 600, margin: 0 }}
            >
              {brand.name}
            </Text>
          )}
          <Section style={{ marginTop: 12 }}>{children}</Section>
          <Hr style={{ borderColor: LINE, margin: '20px 0 12px' }} />
          <Text style={{ color: MUTED, fontSize: 13, margin: 0 }}>
            {brand.name}
            {brand.supportEmail && (
              <>
                {' · '}
                <Link
                  href={`mailto:${brand.supportEmail}`}
                  style={{ color: MUTED, textDecoration: 'underline' }}
                >
                  {brand.supportEmail}
                </Link>
              </>
            )}
          </Text>
        </Container>
      </Body>
    </Html>
  );
};

export default EmailLayout;
