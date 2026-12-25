import type { Brand } from '@/components/shell/BrandProvider';
import EmailLayout, { Action, Paragraph } from './EmailLayout';

const TeamInviteEmail = ({
  brand,
  subject,
  teamName,
  invitationLink,
}: {
  brand: Brand;
  subject: string;
  teamName: string;
  invitationLink: string;
}) => (
  <EmailLayout brand={brand} subject={subject}>
    <Paragraph>
      You have been invited to join the {teamName} team on {brand.name}.
    </Paragraph>
    <Paragraph>
      Click the button below to accept the invitation and join the team.
    </Paragraph>
    <Action brand={brand} href={invitationLink}>
      Join the team
    </Action>
    <Paragraph>
      You have 7 days to accept this invitation before it expires.
    </Paragraph>
  </EmailLayout>
);

export default TeamInviteEmail;
